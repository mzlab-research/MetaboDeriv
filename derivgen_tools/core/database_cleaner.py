import pandas as pd
from rdkit import Chem
from rdkit.Chem import AllChem
from rdkit.Chem.SaltRemover import SaltRemover
import os
import sys

class MetaboliteCleaner:
    """
    Module 1: Database Cleaning Interceptor
    Functionality: Desalting, charge neutralization, and SMILES canonicalization.
    """
    def __init__(self):
        # Define common salts as a string to avoid external file dependencies in PyInstaller
        # This covers common inorganic ions and water (O)
        salt_data = "[Na+]\n[K+]\n[Li+]\n[Cl-]\n[F-]\n[Br-]\n[I-]\n[NH4+]\n[Mg+2]\n[Ca+2]\nO"
        self.remover = SaltRemover(defnData=salt_data)
        
        # Define neutralization reaction rules (SMIRKS)
        # Covers common ionic states in omics research to restore neutral forms
        self.neutralize_rules = [
            ('[O-:1]>>[OH:1]'),
            ('[N+:1]>>[N:1]'),
            ('[S-:1]>>[SH:1]'),
            ('[P-:1]>>[PH:1]')
        ]
        self.neutralize_rxns = [AllChem.ReactionFromSmarts(r) for r in self.neutralize_rules]

    def clean_smiles(self, smiles):
        if not isinstance(smiles, str) or smiles == "":
            return None
        
        try:
            mol = Chem.MolFromSmiles(smiles)
            if mol is None:
                return None
            
            # 1. Desalting: Keep the largest organic fragment
            mol = self.remover.StripMol(mol, dontRemoveEverything=True)
            
            # 2. Neutralization: Attempt to convert ionic species to neutral molecules
            for rxn in self.neutralize_rxns:
                iterations = 0
                while iterations < 10:  # Prevent infinite loops
                    products = rxn.RunReactants((mol,))
                    if not products:
                        break
                    
                    try:
                        temp_mol = products[0][0]
                        Chem.SanitizeMol(temp_mol)
                        mol = temp_mol
                    except Exception:
                        # If sanitization fails (e.g. hypervalent nitrogen from quaternary amine neutralization), abort this reaction
                        break
                    
                    iterations += 1
            
            # 3. Canonicalization: Generate Canonical SMILES and deduplicate
            # isomericSmiles=True preserves stereochemistry if present
            clean_smi = Chem.MolToSmiles(mol, isomericSmiles=True, canonical=True)
            return clean_smi
            
        except Exception:
            return None

def main():
    # Path configuration
    input_path = '/mnt/d/work/huada/ai/metid/tuozhan/HMDB/hmdb_all_with_smiles.csv'
    output_path = '/mnt/d/work/huada/ai/metid/derivgen_tools/data/hmdb_cleaned.csv'
    
    if not os.path.exists(input_path):
        print(f"Error: Input file {input_path} not found.")
        return

    print(f"Starting Database Cleaning Pipeline...")
    print(f"Loading data from: {input_path}")
    df = pd.read_csv(input_path)
    
    cleaner = MetaboliteCleaner()
    
    print(f"Processing {len(df)} records. This utilizes RDKit for chemical sanitization...")
    
    # Execute cleaning
    df['SMILES_Clean'] = df['SMILES'].apply(cleaner.clean_smiles)
    
    # Statistics and saving results
    initial_count = len(df)
    df_cleaned = df.dropna(subset=['SMILES_Clean']).copy()
    df_unique = df_cleaned.drop_duplicates(subset=['SMILES_Clean']).copy()
    
    print("\n--- Cleaning Report ---")
    print(f"Original Records: {initial_count}")
    print(f"Valid Molecules:  {len(df_cleaned)}")
    print(f"Unique SMILES:     {len(df_unique)}")
    print(f"Data saved to:    {output_path}")
    
    df_unique.to_csv(output_path, index=False)
    print("Done!")

if __name__ == "__main__":
    main()
