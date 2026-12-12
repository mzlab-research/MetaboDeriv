# DerivGen

Metabolite Derivatization Virtual Library Generator and Identification Tool

## Project Structure

```
DerivGen/
├── derivgen_tools/     # Python backend (reaction engine, identification)
│   ├── main.py         # Entry point
│   ├── core/           # Core modules
│   │   ├── rules.py              # SMIRKS reaction rules
│   │   ├── manager.py             # Configuration management
│   │   ├── reaction_engine.py     # Derivatization reaction engine
│   │   ├── identi_engine.py       # Identification engine
│   │   ├── orchestrator.py        # Workflow orchestration
│   │   ├── storage_manager.py     # Data storage
│   │   ├── database_cleaner.py    # Database utilities
│   │   ├── visualizer.py          # Structure visualization
│   │   └── MVP_repo/              # MS2 GNN model (SIRIUS integration)
│   └── data/
│       ├── HMDB.db                # Metabolite database
│       └── functional_groups.json  # FG definitions
│
└── derivgen_ui/       # React + Tauri desktop app
    ├── src/            # React frontend
    ├── src-tauri/      # Rust backend
    └── package.json     # Dependencies
```

## Setup

### Python Environment

```bash
conda create -n derivgen python=3.10
conda activate derivgen
pip install rdkit pandas sqlite3
```

### Frontend

```bash
cd derivgen_ui
npm install
```

## Development

### Run Python Backend Tests

```bash
cd derivgen_tools
python main.py
```

### Run Tauri Dev Mode

```bash
cd derivgen_ui
npm run tauri dev
```

### Build for Production

```bash
cd derivgen_ui
npm run tauri build
```

## Key Files

- `derivgen_tools/core/rules.py` - FMP-10, 3-NPH, Dansylation SMIRKS rules
- `derivgen_tools/core/reaction_engine.py` - Multi-level derivatization engine
- `derivgen_tools/core/identi_engine.py` - MS1/MS2 based metabolite identification
- `derivgen_ui/src/App.tsx` - Main React application

## Dependencies

- RDKit (chemistry)
- React + TypeScript (frontend)
- Tauri (desktop framework)
- SQLite3 (database)
