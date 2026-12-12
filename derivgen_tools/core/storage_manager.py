import json
import os
import sqlite3
import pandas as pd

from .naming import build_derivative_id, extract_reagents_summary, format_derivative_name


class StorageManager:
    """
    Handles data persistence using SQLite.
    Stores cleaned metabolites, generated derivatization results, and library metadata.
    """

    def __init__(self, db_path):
        self.db_path = db_path
        self._init_db()

    @staticmethod
    def inspect_db_summary(db_path):
        """Read-only inspection of a SQLite library without modifying or initializing it."""
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            metabolites = conn.execute("SELECT COUNT(*) FROM metabolites").fetchone()[0]
            try:
                derivatives = conn.execute("SELECT COUNT(*) FROM derivatives").fetchone()[0]
            except sqlite3.OperationalError:
                derivatives = 0
            metadata = {}
            try:
                rows = conn.execute("SELECT key, value FROM library_metadata").fetchall()
                for k, v in rows:
                    try:
                        metadata[k] = json.loads(v)
                    except Exception:
                        metadata[k] = v
            except sqlite3.OperationalError:
                pass
            return {
                "metabolites": int(metabolites or 0),
                "derivatives": int(derivatives or 0),
                "metadata": metadata,
            }
        finally:
            conn.close()

    def _init_db(self):
        """Initializes the database tables with performance optimizations."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # High-performance SQLite settings for large datasets
        cursor.execute('PRAGMA journal_mode=WAL;')
        cursor.execute('PRAGMA synchronous=OFF;')

        # Table for cleaned base metabolites
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS metabolites (
                accession TEXT PRIMARY KEY,
                name TEXT,
                formula TEXT,
                exact_mass REAL,
                smiles_original TEXT,
                smiles_clean TEXT,
                inchikey TEXT
            )
        ''')

        # Table for derivatization results
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS derivatives (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_accession TEXT,
                level INTEGER,
                smiles TEXT,
                formula TEXT,
                exact_mass REAL,
                mass_shift REAL,
                inchikey TEXT,
                site_remark TEXT,
                reaction_trace_json TEXT,
                FOREIGN KEY (parent_accession) REFERENCES metabolites (accession)
            )
        ''')

        # Table for Scheme A library provenance metadata
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS library_metadata (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')

        # UPGRADE LOGIC: Add columns if they don't exist
        try:
            cursor.execute("SELECT inchikey FROM derivatives LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute("ALTER TABLE derivatives ADD COLUMN inchikey TEXT")

        try:
            cursor.execute("SELECT inchikey FROM metabolites LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute("ALTER TABLE metabolites ADD COLUMN inchikey TEXT")

        try:
            cursor.execute("SELECT exact_mass FROM metabolites LIMIT 1")
        except sqlite3.OperationalError:
            cursor.execute("ALTER TABLE metabolites ADD COLUMN exact_mass REAL")

        for column in ("site_remark", "reaction_trace_json"):
            try:
                cursor.execute(f"SELECT {column} FROM derivatives LIMIT 1")
            except sqlite3.OperationalError:
                cursor.execute(f"ALTER TABLE derivatives ADD COLUMN {column} TEXT")

        conn.commit()
        conn.close()

    def get_metadata(self):
        conn = sqlite3.connect(self.db_path)
        meta = {}
        try:
            rows = conn.execute("SELECT key, value FROM library_metadata").fetchall()
            for k, v in rows:
                try:
                    meta[k] = json.loads(v)
                except Exception:
                    meta[k] = v
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()
        return meta

    def set_metadata(self, meta_dict):
        if not isinstance(meta_dict, dict) or not meta_dict:
            return
        conn = sqlite3.connect(self.db_path)
        try:
            for k, v in meta_dict.items():
                conn.execute(
                    "INSERT OR REPLACE INTO library_metadata (key, value) VALUES (?, ?)",
                    (str(k), json.dumps(v, ensure_ascii=False)),
                )
            conn.commit()
        finally:
            conn.close()

    def clear_metabolites(self):
        """Clears the metabolites table."""
        conn = sqlite3.connect(self.db_path)
        conn.execute('DELETE FROM metabolites')
        conn.commit()
        conn.close()

    def save_metabolites(self, df, append=False):
        """Saves a dataframe of metabolites to the DB. Supports appending."""
        conn = sqlite3.connect(self.db_path)
        mode = 'append' if append else 'replace'
        df.to_sql('metabolites', conn, if_exists=mode, index=False)
        conn.close()

    def begin_staged_derivatives(self):
        """Creates a fresh staging table so existing derivatives survive aborted runs."""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute('DROP TABLE IF EXISTS derivatives_staging')
            conn.execute('''
                CREATE TABLE derivatives_staging (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    parent_accession TEXT,
                    level INTEGER,
                    smiles TEXT,
                    formula TEXT,
                    exact_mass REAL,
                    mass_shift REAL,
                    inchikey TEXT,
                    site_remark TEXT,
                    reaction_trace_json TEXT
                )
            ''')
            conn.commit()
        finally:
            conn.close()

    def commit_staged_derivatives(self):
        """Atomically replaces derivatives with derivatives_staging inside one transaction."""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute('BEGIN')
            conn.execute('DELETE FROM derivatives')
            conn.execute('''
                INSERT INTO derivatives (
                    parent_accession, level, smiles, formula, exact_mass,
                    mass_shift, inchikey, site_remark, reaction_trace_json
                )
                SELECT
                    parent_accession, level, smiles, formula, exact_mass,
                    mass_shift, inchikey, site_remark, reaction_trace_json
                FROM derivatives_staging
            ''')
            conn.execute('DROP TABLE IF EXISTS derivatives_staging')
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def abort_staged_derivatives(self):
        """Drops derivatives_staging without touching existing derivatives."""
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute('DROP TABLE IF EXISTS derivatives_staging')
            conn.commit()
        finally:
            conn.close()

    def save_derivatives(self, results_list, parent_accession):
        """Saves a list of derivatization results for a specific parent."""
        self.save_derivatives_batch([(parent_accession, results_list)])

    def save_derivatives_batch(self, batch_data, table="derivatives"):
        """
        Saves a large batch of results in a single high-speed transaction.
        batch_data format: [(parent_accession, results_list), ...]
        """
        if table not in ("derivatives", "derivatives_staging"):
            raise ValueError(f"Unsupported derivatives table: {table}")
        if not batch_data:
            return

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        insert_rows = []
        for parent_acc, results in batch_data:
            for item in results:
                insert_rows.append((
                    parent_acc,
                    item['level'],
                    item['smiles'],
                    item['formula'],
                    item['exact_mass'],
                    item['mass_shift'],
                    item.get('inchikey', ''),
                    item.get('site_remark', ''),
                    item.get('reaction_trace_json', '')
                ))

        if insert_rows:
            try:
                cursor.executemany(f'''
                    INSERT INTO {table} (parent_accession, level, smiles, formula, exact_mass, mass_shift, inchikey, site_remark, reaction_trace_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', insert_rows)
                conn.commit()
            except sqlite3.Error:
                conn.rollback()

        conn.close()

    @staticmethod
    def _attach_naming_columns(df):
        """Populate semi-systematic derivative_name, deterministic derivative_id, and reagent."""
        if df.empty:
            for col in ("derivative_id", "derivative_name", "reagent"):
                df[col] = []
            return df
        names, ids, reagents = [], [], []
        for row in df.to_dict(orient="records"):
            trace = row.get("reaction_trace_json") or ""
            remark = row.get("site_remark") or ""
            level = row.get("level")
            ik = row.get("inchikey") or ""
            names.append(format_derivative_name(
                row.get("parent_name"), level=level,
                reaction_trace_json=trace, site_remark=remark,
                inchikey=ik, is_derivative=True,
            ))
            ids.append(build_derivative_id(
                row.get("accession"), level=level,
                reaction_trace_json=trace, site_remark=remark,
                inchikey=ik, fallback_row_id=row.get("id"), is_derivative=True,
            ))
            reagents.append(extract_reagents_summary(trace, remark))
        df["derivative_id"] = ids
        df["derivative_name"] = names
        df["reagent"] = reagents
        return df

    def get_all_derivatives(self):
        """Retrieves all results for the GUI table / exports."""
        conn = sqlite3.connect(self.db_path)
        query = '''
            SELECT d.id, m.name as parent_name, m.accession, d.level, d.exact_mass, d.mass_shift, d.smiles, d.formula, d.inchikey, m.smiles_clean as parent_smiles, d.site_remark, d.reaction_trace_json
            FROM derivatives d
            JOIN metabolites m ON d.parent_accession = m.accession
        '''
        df = pd.read_sql_query(query, conn)
        conn.close()
        return self._attach_naming_columns(df)

    def get_derivatives_page(self, page=0, page_size=50, search="", level=None):
        """Server-side paginated query for Results Hub (handles 100k+ rows smoothly)."""
        page = max(0, int(page or 0))
        page_size = max(1, min(500, int(page_size or 50)))
        search_txt = str(search or "").strip()

        conn = sqlite3.connect(self.db_path)
        try:
            total_derivatives, total_parents = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT parent_accession) FROM derivatives"
            ).fetchone()
            level_rows = conn.execute(
                "SELECT level, COUNT(*) FROM derivatives GROUP BY level ORDER BY level"
            ).fetchall()
            level_counts = {str(lv): int(cnt) for lv, cnt in level_rows if lv is not None}

            clauses = []
            params = []
            if level is not None and str(level) != "" and str(level).lower() != "all":
                clauses.append("d.level = ?")
                params.append(int(level))
            if search_txt:
                like = f"%{search_txt}%"
                clauses.append(
                    "(m.name LIKE ? OR m.accession LIKE ? OR IFNULL(d.site_remark, '') LIKE ? OR IFNULL(d.inchikey, '') LIKE ?)"
                )
                params.extend([like, like, like, like])
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

            total_filtered = conn.execute(
                f"SELECT COUNT(*) FROM derivatives d JOIN metabolites m ON d.parent_accession = m.accession {where_sql}",
                params,
            ).fetchone()[0]

            query = f'''
                SELECT d.id, m.name as parent_name, m.accession, d.level, d.exact_mass,
                       d.mass_shift, d.smiles, d.formula, d.inchikey,
                       m.smiles_clean as parent_smiles, d.site_remark, d.reaction_trace_json
                FROM derivatives d
                JOIN metabolites m ON d.parent_accession = m.accession
                {where_sql}
                ORDER BY d.id
                LIMIT ? OFFSET ?
            '''
            df = self._attach_naming_columns(pd.read_sql_query(query, conn, params=params + [page_size, page * page_size]))
            return {
                "rows": df.to_dict(orient="records"),
                "total_filtered": int(total_filtered or 0),
                "total_derivatives": int(total_derivatives or 0),
                "total_parents": int(total_parents or 0),
                "level_counts": level_counts,
                "page": page,
                "page_size": page_size,
            }
        finally:
            conn.close()

    def get_derivative_status(self):
        """当前库的衍生物概况(用于覆盖前确认):条数、涉及母体数、母体总数。"""
        conn = sqlite3.connect(self.db_path)
        n, p = conn.execute("SELECT COUNT(*), COUNT(DISTINCT parent_accession) FROM derivatives").fetchone()
        m = conn.execute("SELECT COUNT(*) FROM metabolites").fetchone()[0]
        conn.close()
        return {"derivatives": n, "parents_with_derivatives": p, "metabolites": m}

    def clear_derivatives(self):
        """Clears the derivatives table for a new run."""
        conn = sqlite3.connect(self.db_path)
        conn.execute('DELETE FROM derivatives')
        conn.commit()
        conn.close()
