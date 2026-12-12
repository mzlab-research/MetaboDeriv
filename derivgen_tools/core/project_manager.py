import datetime
import json
from pathlib import Path
import re
import shutil


SENSITIVE_PARAM_KEYS = {"api_key", "dashscope_api_key", "ms2agent_api_key", "aliyun_api_key", "bailian_api_key"}


def _now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _slugify(text, max_len=40):
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(text or "")).strip("_")
    return (cleaned[:max_len] or "project").strip("_") or "project"


def _sanitize_parameters(params):
    if not isinstance(params, dict):
        return {}
    return {
        k: v for k, v in params.items()
        if str(k).lower() not in SENSITIVE_PARAM_KEYS
    }


def _normalize_mode(mode):
    return "neg" if str(mode or "").strip().lower() == "neg" else "pos"


class ProjectManager:
    """Manages experimental projects (metadata) and independent annotation runs under outputs/projects/."""

    def __init__(self, output_dir):
        self.output_dir = Path(output_dir)
        self.projects_dir = self.output_dir / "projects"
        self.index_path = self.projects_dir / "index.json"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self._migrate_legacy_if_needed()
        self._migrate_v1_projects_if_needed()

    def _validate_id(self, value, label="project_id"):
        cleaned = str(value or "").strip()
        if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
            raise ValueError(f"Invalid {label}: {value!r}")
        return cleaned

    def _project_dir(self, project_id):
        return self.projects_dir / self._validate_id(project_id, "project_id")

    def _run_path(self, project_id, run_id):
        pid = self._validate_id(project_id, "project_id")
        rid = self._validate_id(run_id, "run_id")
        return self.projects_dir / pid / "runs" / f"{rid}.json"

    def _atomic_write_json(self, path, payload):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _read_index(self):
        if not self.index_path.exists():
            return {"schema_version": 2, "projects": []}
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("projects"), list):
                return raw
        except Exception:
            pass
        return {"schema_version": 2, "projects": []}

    def _write_index(self, projects_list):
        ordered = sorted(
            list(projects_list or []),
            key=lambda item: str(item.get("updated_at") or ""),
            reverse=True,
        )
        self._atomic_write_json(self.index_path, {"schema_version": 2, "projects": ordered})

    def _make_run_summary(self, run_doc):
        params = run_doc.get("parameters") or {}
        return {
            "run_id": run_doc["run_id"],
            "name": run_doc["name"],
            "saved_at": run_doc.get("saved_at") or "",
            "database": run_doc.get("database") or params.get("database") or "",
            "ms2_method": run_doc.get("ms2_method") or params.get("ms2_method") or "ms1",
            "mode": _normalize_mode(run_doc.get("mode") or params.get("mode")),
            "ppm_tol": run_doc.get("ppm_tol", params.get("ppm_tol", 15)),
            "ms2_tol": run_doc.get("ms2_tol", params.get("ms2_tol", 20)),
            "peak_table": run_doc.get("peak_table") or params.get("peak_table") or "",
            "mgf_path": run_doc.get("mgf_path") or params.get("mgf_path") or "",
            "peak_count": int(run_doc.get("peak_count", len(run_doc.get("data") or []))),
            "total_candidates": int(run_doc.get("total_candidates", 0)),
        }

    def _make_project_summary(self, project_doc):
        runs = list(project_doc.get("runs") or [])
        latest = runs[0] if runs else {}
        return {
            "id": project_doc["id"],
            "name": project_doc["name"],
            "default_library": project_doc.get("default_library") or "",
            "reagent": project_doc.get("reagent") or "",
            "sample_type": project_doc.get("sample_type") or "",
            "instrument": project_doc.get("instrument") or "",
            "default_mode": _normalize_mode(project_doc.get("default_mode")),
            "notes": project_doc.get("notes") or "",
            "created_at": project_doc.get("created_at") or "",
            "updated_at": project_doc.get("updated_at") or "",
            "run_count": len(runs),
            "latest_run_id": latest.get("run_id") or "",
            "latest_run_name": latest.get("name") or "",
            "latest_run_at": latest.get("saved_at") or "",
            # Backward-compatible convenience fields
            "database": latest.get("database") or project_doc.get("default_library") or "",
            "ms2_method": latest.get("ms2_method") or "",
            "peak_count": int(latest.get("peak_count") or 0),
            "total_candidates": int(latest.get("total_candidates") or 0),
            "peak_table": latest.get("peak_table") or "",
        }

    def _build_run_doc(self, project_id, data, parameters, run_name=None, saved_at=None, run_id=None):
        data = list(data or [])
        params = _sanitize_parameters(parameters)
        now = saved_at or _now_iso()
        peak_stem = Path(str(params.get("peak_table") or "run")).stem
        ms2_method = str(params.get("ms2_method") or "ms1")
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        final_run_name = (
            str(run_name).strip() if run_name and str(run_name).strip()
            else f"{peak_stem}_{ms2_method}_{datetime.datetime.now().strftime('%m%d_%H%M')}"
        )
        if run_id:
            rid = self._validate_id(run_id, "run_id")
        else:
            base_rid = f"run_{ts}_{_slugify(final_run_name, max_len=28)}"
            rid = base_rid
            suffix = 2
            while self._run_path(project_id, rid).exists():
                rid = f"{base_rid}_{suffix}"
                suffix += 1
        total_candidates = sum(len(pk.get("candidates") or []) for pk in data)
        return {
            "schema_version": 2,
            "run_id": rid,
            "name": final_run_name,
            "saved_at": now,
            "database": params.get("database") or "",
            "ms2_method": ms2_method,
            "mode": _normalize_mode(params.get("mode")),
            "ppm_tol": params.get("ppm_tol", 15),
            "ms2_tol": params.get("ms2_tol", 20),
            "peak_table": params.get("peak_table") or "",
            "mgf_path": params.get("mgf_path") or "",
            "peak_count": len(data),
            "total_candidates": total_candidates,
            "parameters": params,
            "data": data,
        }

    def _upsert_index(self, summary):
        index = self._read_index()
        projects = [item for item in (index.get("projects") or []) if item.get("id") != summary["id"]]
        projects.insert(0, summary)
        self._write_index(projects)

    def _rebuild_index_from_disk(self):
        summaries = []
        for pdir in sorted(self.projects_dir.iterdir()):
            pfile = pdir / "project.json"
            if not pdir.is_dir() or not pfile.exists():
                continue
            try:
                doc = json.loads(pfile.read_text(encoding="utf-8"))
                if isinstance(doc, dict) and doc.get("id"):
                    summaries.append(self._make_project_summary(doc))
            except Exception:
                continue
        self._write_index(summaries)

    def _migrate_legacy_if_needed(self):
        if self.index_path.exists():
            return
        legacy_path = self.output_dir / "last_identification.json"
        if not legacy_path.exists():
            self._write_index([])
            return
        try:
            legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
            data = legacy.get("data") or []
            if isinstance(data, list) and data:
                params = _sanitize_parameters(legacy.get("parameters") or {})
                saved_at = legacy.get("saved_at") or _now_iso()
                stem = Path(str(params.get("peak_table") or "legacy")).stem
                db_stem = Path(str(params.get("database") or "HMDB")).stem
                proj = self.create_project(
                    name=f"{stem}_{db_stem}",
                    default_library=params.get("database") or "",
                    default_mode=_normalize_mode(params.get("mode")),
                    notes="Migrated from last_identification.json",
                    created_at=saved_at,
                )
                self.add_run(
                    proj["id"],
                    data=data,
                    parameters=params,
                    run_name=f"{stem}_{params.get('ms2_method') or 'ms1'}",
                    saved_at=saved_at,
                )
                return
        except Exception:
            pass
        self._write_index([])

    def _migrate_v1_projects_if_needed(self):
        migrated = False
        for pdir in sorted(self.projects_dir.iterdir()):
            pfile = pdir / "project.json"
            if not pdir.is_dir() or not pfile.exists():
                continue
            try:
                raw = json.loads(pfile.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(raw, dict):
                continue
            is_v1 = raw.get("schema_version", 1) < 2 or ("data" in raw and "runs" not in raw)
            if not is_v1:
                continue
            pid = raw.get("id") or pdir.name
            params = _sanitize_parameters(raw.get("parameters") or {})
            data = raw.get("data") or []
            created_at = raw.get("created_at") or raw.get("updated_at") or _now_iso()
            saved_at = raw.get("saved_at") or raw.get("updated_at") or created_at
            runs = []
            if isinstance(data, list) and data:
                run_doc = self._build_run_doc(
                    pid,
                    data=data,
                    parameters=params,
                    run_name=raw.get("name") or "Run 1",
                    saved_at=saved_at,
                )
                self._atomic_write_json(self._run_path(pid, run_doc["run_id"]), run_doc)
                runs.append(self._make_run_summary(run_doc))
            v2_doc = {
                "schema_version": 2,
                "id": pid,
                "name": raw.get("name") or pid,
                "default_library": params.get("database") or raw.get("database") or "",
                "reagent": raw.get("reagent") or "",
                "sample_type": raw.get("sample_type") or "",
                "instrument": raw.get("instrument") or "",
                "default_mode": _normalize_mode(params.get("mode") or raw.get("default_mode")),
                "notes": raw.get("notes") or "",
                "created_at": created_at,
                "updated_at": raw.get("updated_at") or saved_at,
                "runs": runs,
            }
            self._atomic_write_json(pfile, v2_doc)
            migrated = True

        index_raw = self._read_index()
        if migrated or index_raw.get("schema_version", 1) < 2:
            self._rebuild_index_from_disk()

    def list_projects(self):
        items = list(self._read_index().get("projects") or [])
        items.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        return items

    def get_project(self, project_id):
        pfile = self._project_dir(project_id) / "project.json"
        if not pfile.exists():
            return None
        return json.loads(pfile.read_text(encoding="utf-8"))

    def create_project(self, name, default_library="", reagent="", sample_type="",
                       instrument="", default_mode="pos", notes="", created_at=None):
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("Project name cannot be empty")
        now = created_at or _now_iso()
        index = self._read_index()
        existing_ids = {item.get("id") for item in (index.get("projects") or [])}
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        base_id = f"{ts}_{_slugify(clean_name)}"
        pid = base_id
        suffix = 2
        while pid in existing_ids or (self.projects_dir / pid).exists():
            pid = f"{base_id}_{suffix}"
            suffix += 1

        doc = {
            "schema_version": 2,
            "id": pid,
            "name": clean_name,
            "default_library": str(default_library or "").strip(),
            "reagent": str(reagent or "").strip(),
            "sample_type": str(sample_type or "").strip(),
            "instrument": str(instrument or "").strip(),
            "default_mode": _normalize_mode(default_mode),
            "notes": str(notes or ""),
            "created_at": now,
            "updated_at": now,
            "runs": [],
        }
        pdir = self._project_dir(pid)
        (pdir / "runs").mkdir(parents=True, exist_ok=True)
        self._atomic_write_json(pdir / "project.json", doc)
        self._upsert_index(self._make_project_summary(doc))
        return doc

    def update_project(self, project_id, name=None, default_library=None, reagent=None,
                       sample_type=None, instrument=None, default_mode=None, notes=None):
        pid = self._validate_id(project_id, "project_id")
        doc = self.get_project(pid)
        if doc is None:
            raise ValueError(f"Project not found: {pid}")
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name:
                raise ValueError("Project name cannot be empty")
            doc["name"] = clean_name
        if default_library is not None:
            doc["default_library"] = str(default_library).strip()
        if reagent is not None:
            doc["reagent"] = str(reagent).strip()
        if sample_type is not None:
            doc["sample_type"] = str(sample_type).strip()
        if instrument is not None:
            doc["instrument"] = str(instrument).strip()
        if default_mode is not None:
            doc["default_mode"] = _normalize_mode(default_mode)
        if notes is not None:
            doc["notes"] = str(notes)
        doc["updated_at"] = _now_iso()
        self._atomic_write_json(self._project_dir(pid) / "project.json", doc)
        self._upsert_index(self._make_project_summary(doc))
        return doc

    def rename_project(self, project_id, new_name):
        doc = self.update_project(project_id, name=new_name)
        return self._make_project_summary(doc)

    def add_run(self, project_id, data, parameters, run_name=None, saved_at=None, run_id=None):
        pid = self._validate_id(project_id, "project_id")
        doc = self.get_project(pid)
        if doc is None:
            raise ValueError(f"Project not found: {pid}")

        run_doc = self._build_run_doc(
            pid,
            data=data,
            parameters=parameters,
            run_name=run_name,
            saved_at=saved_at,
            run_id=run_id,
        )
        self._atomic_write_json(self._run_path(pid, run_doc["run_id"]), run_doc)
        run_summary = self._make_run_summary(run_doc)

        runs = [r for r in (doc.get("runs") or []) if r.get("run_id") != run_doc["run_id"]]
        runs.insert(0, run_summary)
        doc["runs"] = runs
        if not doc.get("default_library") and run_summary.get("database"):
            doc["default_library"] = run_summary["database"]
        doc["updated_at"] = run_doc["saved_at"] or _now_iso()
        self._atomic_write_json(self._project_dir(pid) / "project.json", doc)

        proj_summary = self._make_project_summary(doc)
        self._upsert_index(proj_summary)
        return {"project": proj_summary, "run": run_summary}

    def load_run(self, project_id, run_id=None):
        pid = self._validate_id(project_id, "project_id")
        doc = self.get_project(pid)
        if doc is None:
            return None
        runs = list(doc.get("runs") or [])
        target_rid = run_id or (runs[0]["run_id"] if runs else None)
        run_doc = None
        if target_rid:
            rfile = self._run_path(pid, target_rid)
            if rfile.exists():
                run_doc = json.loads(rfile.read_text(encoding="utf-8"))
        return {"project": doc, "run": run_doc}

    def rename_run(self, project_id, run_id, new_name):
        clean_name = str(new_name or "").strip()
        if not clean_name:
            raise ValueError("Run name cannot be empty")
        pid = self._validate_id(project_id, "project_id")
        rid = self._validate_id(run_id, "run_id")
        doc = self.get_project(pid)
        if doc is None:
            raise ValueError(f"Project not found: {pid}")
        rfile = self._run_path(pid, rid)
        if not rfile.exists():
            raise ValueError(f"Run not found: {rid}")

        run_doc = json.loads(rfile.read_text(encoding="utf-8"))
        run_doc["name"] = clean_name
        self._atomic_write_json(rfile, run_doc)

        updated_run_summary = None
        for item in doc.get("runs") or []:
            if item.get("run_id") == rid:
                item["name"] = clean_name
                updated_run_summary = item
                break
        if updated_run_summary is None:
            updated_run_summary = self._make_run_summary(run_doc)
            doc.setdefault("runs", []).insert(0, updated_run_summary)

        doc["updated_at"] = _now_iso()
        self._atomic_write_json(self._project_dir(pid) / "project.json", doc)
        self._upsert_index(self._make_project_summary(doc))
        return updated_run_summary

    def delete_run(self, project_id, run_id):
        pid = self._validate_id(project_id, "project_id")
        rid = self._validate_id(run_id, "run_id")
        doc = self.get_project(pid)
        if doc is None:
            return False
        rfile = self._run_path(pid, rid)
        existed = rfile.exists()
        if existed:
            rfile.unlink()
        old_runs = list(doc.get("runs") or [])
        new_runs = [r for r in old_runs if r.get("run_id") != rid]
        if len(new_runs) != len(old_runs) or existed:
            doc["runs"] = new_runs
            doc["updated_at"] = _now_iso()
            self._atomic_write_json(self._project_dir(pid) / "project.json", doc)
            self._upsert_index(self._make_project_summary(doc))
            return True
        return False

    def load_project(self, project_id, run_id=None):
        loaded = self.load_run(project_id, run_id=run_id)
        if loaded is None:
            return None
        doc = loaded["project"]
        run_doc = loaded["run"]
        if run_doc is None:
            return {
                **doc,
                "active_run_id": None,
                "active_run_name": "",
                "saved_at": doc.get("updated_at") or "",
                "parameters": {
                    "database": doc.get("default_library") or "",
                    "mode": doc.get("default_mode") or "pos",
                },
                "data": [],
                "peak_count": 0,
                "total_candidates": 0,
            }
        return {
            **doc,
            "active_run_id": run_doc["run_id"],
            "active_run_name": run_doc["name"],
            "saved_at": run_doc.get("saved_at") or doc.get("updated_at") or "",
            "parameters": run_doc.get("parameters") or {},
            "data": run_doc.get("data") or [],
            "peak_count": int(run_doc.get("peak_count", len(run_doc.get("data") or []))),
            "total_candidates": int(run_doc.get("total_candidates", 0)),
        }

    def save_project(self, data, parameters, name=None, project_id=None, overwrite=False,
                     notes="", saved_at=None, run_name=None):
        data = list(data or [])
        params = _sanitize_parameters(parameters)
        now = saved_at or _now_iso()

        if project_id:
            existing = self.get_project(project_id)
            if existing is not None:
                added = self.add_run(
                    project_id,
                    data=data,
                    parameters=params,
                    run_name=run_name or (name if name and str(name).strip() != existing.get("name") else None),
                    saved_at=now,
                )
                return {
                    **added["project"],
                    "run_id": added["run"]["run_id"],
                    "run_name": added["run"]["name"],
                }

        peak_stem = Path(str(params.get("peak_table") or "run")).stem
        db_stem = Path(str(params.get("database") or "HMDB")).stem
        final_proj_name = (
            str(name).strip() if name and str(name).strip()
            else f"{peak_stem}_{db_stem}_{datetime.datetime.now().strftime('%m%d_%H%M')}"
        )
        proj = self.create_project(
            name=final_proj_name,
            default_library=params.get("database") or "",
            default_mode=_normalize_mode(params.get("mode")),
            notes=notes,
            created_at=now,
        )
        added = self.add_run(
            proj["id"],
            data=data,
            parameters=params,
            run_name=run_name,
            saved_at=now,
        )
        return {
            **added["project"],
            "run_id": added["run"]["run_id"],
            "run_name": added["run"]["name"],
        }

    def delete_project(self, project_id):
        pid = self._validate_id(project_id, "project_id")
        pdir = self._project_dir(pid)
        existed = pdir.exists()
        if existed:
            shutil.rmtree(pdir)
        index = self._read_index()
        projects = list(index.get("projects") or [])
        new_projects = [item for item in projects if item.get("id") != pid]
        if len(new_projects) != len(projects):
            self._write_index(new_projects)
            existed = True
        return existed

    def export_project_bundle(self, target_path, project_id=None, run_id=None,
                              data=None, parameters=None, name=None):
        runs_payload = []
        if project_id:
            doc = self.get_project(project_id)
            if doc is None:
                raise ValueError(f"Project not found: {project_id}")
            proj_meta = {
                "name": name or doc.get("name") or project_id,
                "default_library": doc.get("default_library") or "",
                "reagent": doc.get("reagent") or "",
                "sample_type": doc.get("sample_type") or "",
                "instrument": doc.get("instrument") or "",
                "default_mode": _normalize_mode(doc.get("default_mode")),
                "notes": doc.get("notes") or "",
            }
            target_runs = [r for r in (doc.get("runs") or []) if not run_id or r.get("run_id") == run_id]
            if run_id and not target_runs:
                raise ValueError(f"Run not found: {run_id}")
            for r_sum in target_runs:
                rfile = self._run_path(project_id, r_sum["run_id"])
                if not rfile.exists():
                    continue
                r_doc = json.loads(rfile.read_text(encoding="utf-8"))
                r_doc["parameters"] = _sanitize_parameters(r_doc.get("parameters") or {})
                runs_payload.append(r_doc)
        else:
            bundle_params = _sanitize_parameters(parameters or {})
            bundle_data = list(data or [])
            proj_meta = {
                "name": name or "metaboDeriv Project",
                "default_library": bundle_params.get("database") or "",
                "reagent": "",
                "sample_type": "",
                "instrument": "",
                "default_mode": _normalize_mode(bundle_params.get("mode")),
                "notes": "",
            }
            if bundle_data or bundle_params:
                runs_payload.append({
                    "schema_version": 2,
                    "run_id": "run_snapshot",
                    "name": proj_meta["name"],
                    "saved_at": _now_iso(),
                    "parameters": bundle_params,
                    "data": bundle_data,
                })

        primary_run = runs_payload[0] if runs_payload else {}
        bundle = {
            "bundle_type": "derivgen_project",
            "schema_version": 2,
            "exported_at": _now_iso(),
            **proj_meta,
            "runs": runs_payload,
            # Convenience / legacy compatibility mirrors
            "parameters": _sanitize_parameters(primary_run.get("parameters") or {}),
            "data": primary_run.get("data") or [],
        }
        out_path = Path(target_path)
        self._atomic_write_json(out_path, bundle)
        return str(out_path)

    def import_project_bundle(self, source_path):
        src = Path(source_path)
        payload = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Invalid project bundle JSON")
        has_runs = isinstance(payload.get("runs"), list)
        has_data = isinstance(payload.get("data"), list)
        if not has_runs and not has_data:
            raise ValueError("Invalid project bundle JSON: missing 'runs' or 'data' list")

        top_params = _sanitize_parameters(payload.get("parameters") or {})
        proj = self.create_project(
            name=payload.get("name") or src.stem,
            default_library=payload.get("default_library") or top_params.get("database") or "",
            reagent=payload.get("reagent") or "",
            sample_type=payload.get("sample_type") or "",
            instrument=payload.get("instrument") or "",
            default_mode=_normalize_mode(payload.get("default_mode") or top_params.get("mode")),
            notes=payload.get("notes") or f"Imported from {src.name}",
        )
        runs_to_import = list(payload.get("runs") or []) if has_runs else []
        if not has_runs and payload.get("data"):
            runs_to_import = [{
                "name": payload.get("name") or src.stem,
                "saved_at": payload.get("exported_at") or _now_iso(),
                "parameters": top_params,
                "data": payload["data"],
            }]

        # Re-insert oldest first so runs[0] ends up as the newest run
        for r_item in reversed(runs_to_import):
            if not isinstance(r_item, dict):
                continue
            r_data = r_item.get("data") or []
            r_params = _sanitize_parameters(r_item.get("parameters") or {})
            self.add_run(
                proj["id"],
                data=r_data,
                parameters=r_params,
                run_name=r_item.get("name"),
                saved_at=r_item.get("saved_at"),
            )

        summary = self._make_project_summary(self.get_project(proj["id"]))
        return {"meta": summary, "project": self.load_project(proj["id"])}
