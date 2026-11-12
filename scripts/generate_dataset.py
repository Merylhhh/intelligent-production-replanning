"""Generer le dataset sans PostgreSQL, sans ecraser un fichier existant."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import load_settings
from app.services.data_service import synthetic_factory

if __name__ == "__main__":
    folder = load_settings().synthetic_data_path
    folder.mkdir(parents=True,exist_ok=True)
    with (folder / "factory.json").open("x",encoding="utf-8") as stream:
        stream.write(synthetic_factory().model_dump_json(indent=2))
    print("Dataset synthetique cree.")
