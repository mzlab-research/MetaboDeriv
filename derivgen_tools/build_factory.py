import os
import time
from core.orchestrator import Orchestrator
import pandas as pd

def progress_printer(current, total):
    percent = (current / total) * 100
    print(f"  [Progress] {percent:.1f}% ({current}/{total})")

def build_builtin_library():
    """
    Builds the built-in cleaned metabolite library from raw HMDB data.
    Uses multi-core parallel processing and reports real-time progress.
    """
    workspace = "/mnt/d/work/huada/ai/metid/derivgen_tools"
    raw_csv = "/mnt/d/work/huada/ai/metid/tuozhan/HMDB/hmdb_all_with_smiles.csv"
    output_csv = os.path.join(workspace, "data", "hmdb_cleaned.csv")
    
    if not os.path.exists(raw_csv):
        print(f"Error: Raw data not found at {raw_csv}")
        return

    print("=== Built-in Library Factory: STARTING ===")
    orch = Orchestrator(workspace)
    
    # Reset any existing DB to ensure a fresh start
    orch.storage.clear_metabolites()
    
    start_time = time.time()
    
    # Run the parallel cleaning and import pipeline with progress callback
    clean_count = orch.import_and_clean_database(raw_csv, target_db="HMDB.db", progress_callback=progress_printer)
    
    end_time = time.time()
    duration = end_time - start_time
    
    print(f"\n=== Factory Report ===")
    print(f"Total Processed: {clean_count} records.")
    print(f"Time Taken:      {duration/60:.2f} minutes.")
    print(f"Average Speed:   {clean_count/duration:.2f} molecules/sec.")
    
    # Export CSV snapshot
    print(f"Exporting CSV snapshot to: {output_csv}")
    import sqlite3
    conn = sqlite3.connect(os.path.join(workspace, "data", "HMDB.db"))
    df = pd.read_sql_query("SELECT * FROM metabolites", conn)
    df.to_csv(output_csv, index=False)
    conn.close()
    
    print("=== Built-in Library Factory: COMPLETED ===")

if __name__ == "__main__":
    build_builtin_library()
