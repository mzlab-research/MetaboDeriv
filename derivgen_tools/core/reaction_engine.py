from rdkit import Chem
from rdkit.Chem import AllChem
from rdkit.Chem import Descriptors
from collections import deque
import json

class DerivatizationEngine:
    """
    Module 2: General Derivatization Engine
    Functionality: Performs multi-level chemical reactions based on SMIRKS rules, 
    supporting isomer generation and deduplication.
    """
    def __init__(self):
        pass

    def run_derivatization(self, base_smiles, smirks_input, max_iters=2):
        """
        Executes multi-level derivatization reactions and records reaction-site provenance.
        :param base_smiles: Original metabolite SMILES
        :param smirks_input: Rule string, rule dictionary, or a list of either form
        :param max_iters: Maximum derivatization iterations (1=Single, 2=Double...)
        :return: List of dictionaries containing product information
        """
        mol = Chem.MolFromSmiles(base_smiles)
        if mol is None:
            return []

        if isinstance(smirks_input, (str, dict)):
            smirks_input = [smirks_input]
        rule_specs = []
        for item in smirks_input:
            if isinstance(item, dict):
                spec = {
                    "reagent": item.get("reagent", "Custom"),
                    "target": item.get("target", "Custom Rule"),
                    "smirks": item.get("smirks", "")
                }
                rule_specs.append(spec)
            else:
                rule_specs.extend({
                    "reagent": "Custom", "target": "Custom Rule", "smirks": s
                } for s in str(item).split('.'))

        reactions = []
        for spec in rule_specs:
            try:
                rxn = AllChem.ReactionFromSmarts(spec["smirks"])
                if rxn:
                    reactions.append((rxn, spec))
            except Exception:
                continue

        if not reactions:
            return []

        base_mass = Descriptors.ExactMolWt(mol)
        base_atoms = list(mol.GetAtoms())
        results = {}
        queue = deque([(mol, 0, list(range(mol.GetNumAtoms())), [])])

        while queue:
            curr_mol, level, origins, history = queue.popleft()
            if level >= max_iters:
                continue

            for rxn, spec in reactions:
                for atom in curr_mol.GetAtoms():
                    for prop in ("react_atom_idx", "old_mapno", "_ReactionDegreeChanged"):
                        if atom.HasProp(prop):
                            atom.ClearProp(prop)
                try:
                    products_tuples = rxn.RunReactants((curr_mol,))
                except Exception:
                    continue

                for prod_tuple in list(products_tuples)[:100]:
                    prod = prod_tuple[0]
                    try:
                        Chem.SanitizeMol(prod)
                        product_origins = [None] * prod.GetNumAtoms()
                        changed_origins = []
                        mapped_origins = []
                        for atom in prod.GetAtoms():
                            if not atom.HasProp("react_atom_idx"):
                                continue
                            reactant_idx = atom.GetIntProp("react_atom_idx")
                            origin = origins[reactant_idx] if 0 <= reactant_idx < len(origins) else None
                            product_origins[atom.GetIdx()] = origin
                            if origin is not None and atom.HasProp("old_mapno"):
                                mapped_origins.append(origin)
                            if origin is not None and atom.HasProp("_ReactionDegreeChanged"):
                                changed_origins.append(origin)

                        site_origins = changed_origins or mapped_origins
                        site_atoms = []
                        for origin in dict.fromkeys(site_origins):
                            atom = base_atoms[origin]
                            site_atoms.append({"index": origin, "label": f"{atom.GetSymbol()}{origin + 1}"})
                        trace = history + [{
                            "step": level + 1,
                            "reagent": spec["reagent"],
                            "target": spec["target"],
                            "site_atoms": site_atoms,
                        }]
                        remark_parts = []
                        for step in trace:
                            labels = ",".join(a["label"] for a in step["site_atoms"])
                            part = f"L{step['step']} · {step['reagent']} · {step['target']}"
                            remark_parts.append(f"{part} · {labels}" if labels else part)
                        prod_smi = Chem.MolToSmiles(prod, isomericSmiles=True, canonical=True)

                        if prod_smi not in results:
                            prod_mass = Descriptors.ExactMolWt(prod)
                            results[prod_smi] = {
                                "smiles": prod_smi,
                                "parent_smiles": base_smiles,
                                "level": level + 1,
                                "exact_mass": round(prod_mass, 6),
                                "mass_shift": round(prod_mass - base_mass, 6),
                                "formula": Chem.rdMolDescriptors.CalcMolFormula(prod),
                                "inchikey": Chem.MolToInchiKey(prod),
                                "site_remark": " → ".join(remark_parts),
                                "reaction_trace_json": json.dumps(trace, ensure_ascii=False)
                            }
                            queue.append((prod, level + 1, product_origins, trace))
                    except Exception:
                        continue

        return list(results.values())

def test_engine():
    """Basic engine testing script"""
    engine = DerivatizationEngine()
    
    # Test Case: Single/Double Acetylation of Dopamine
    dopamine = "NCCc1ccc(O)c(O)c1"
    # Acetylation Rule: Phenolic Hydroxyl [c:1][OH:2] -> [c:1][O:2]C(=O)C
    smirks_rule = "[c:1][OH:2] >> [c:1][O:2]C(=O)C"
    
    print(f"Testing Dopamine with Acetylation (Max 2 iters)...")
    results = engine.run_derivatization(dopamine, smirks_rule, max_iters=2)
    
    print(f"Generated {len(results)} distinct products:")
    for i, res in enumerate(results):
        print(f"{i+1}. Level {res['level']} | Mass: {res['exact_mass']} (+{res['mass_shift']}) | SMILES: {res['smiles']}")

if __name__ == "__main__":
    test_engine()
