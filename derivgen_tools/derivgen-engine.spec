# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

hidden_mods = collect_submodules('rdkit')
meta_data = copy_metadata('rdkit')
rdkit_data = collect_data_files('rdkit')

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('data/*.db', 'data'),
        ('data/*.json', 'data'),
        ('core/ms2agent_vendor', 'core/ms2agent_vendor'),
    ] + meta_data + rdkit_data,
    hiddenimports=[
        'sklearn', 'sklearn.linear_model', 'sklearn.preprocessing', 'sklearn.pipeline',
        'scipy', 'pandas', 'numpy', 'matplotlib', 'tqdm', 'requests', 'openai',
    ] + hidden_mods,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'dgl', 'dgllife', 'torch_geometric', 'pytorch_lightning', 'ray', 'matchms'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='metaboderiv-engine',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
