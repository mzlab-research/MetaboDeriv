import json
import os

class ConfigurationManager:
    """
    Manages Functional Groups, Reagents, and their Mappings.
    Provides logic to link reagents to specific chemical targets.
    """
    def __init__(self, config_dir):
        self.fg_file = os.path.join(config_dir, "functional_groups.json")
        self.reagent_file = os.path.join(config_dir, "reagents.json")
        
        # Default Functional Groups (Standard SMARTS)
        self.default_fgs = {
            "Phenolic Hydroxyl": "[OH]c1ccccc1",
            "Primary Amine": "[NX3H2][#6]",
            "Secondary Amine": "[NX3;H1;!$(NC=[!#6]);!$(NC#[!#6])]([#6])[#6]",
            "Carboxylic Acid": "[CX3](=O)[OX2H1]",
            "Carbonyl (Aldehyde/Ketone)": "[CX3]=[OX1]",
            "Alcoholic Hydroxyl": "[OX2H1][CX4]"
        }
        
        self.fgs = self._load_or_init(self.fg_file, self.default_fgs)
        self.reagents = self._load_or_init(self.reagent_file, {})

    def _load_or_init(self, file_path, default_data):
        if os.path.exists(file_path):
            with open(file_path, "r") as f:
                return json.load(f)
        return default_data

    def save_config(self):
        os.makedirs(os.path.dirname(self.fg_file), exist_ok=True)
        with open(self.fg_file, "w") as f:
            json.dump(self.fgs, f, indent=4)
        with open(self.reagent_file, "w") as f:
            json.dump(self.reagents, f, indent=4)

    def add_functional_group(self, name, smarts):
        self.fgs[name] = smarts
        self.save_config()

    def add_reagent(self, name, targets, rules, mass_shift=None, description="", ms2_context=None):
        entry = {
            "targets": targets,
            "rules": rules,
            "description": description
        }
        if isinstance(ms2_context, dict) and ms2_context:
            entry["ms2_context"] = ms2_context
        self.reagents[name] = entry
        self.save_config()

    def delete_reagent(self, name):
        if name in self.reagents:
            del self.reagents[name]
            self.save_config()
            return True
        return False

    def get_reagent_info(self, name):
        return self.reagents.get(name)

    def list_all(self):
        return {
            "functional_groups": self.fgs,
            "reagents": self.reagents
        }
