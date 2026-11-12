"""Les sources de migration/API sont analysables sans leurs runtimes externes."""
import ast
from pathlib import Path
from app.schemas.domain import Factory
from app.services.data_service import synthetic_factory


def test_saved_synthetic_dataset_matches_generator():
    factory = Factory.model_validate_json(Path('data/synthetic/factory.json').read_text(encoding='utf-8'))
    assert factory == synthetic_factory()


def test_python_sources_parse():
    for folder in ('app','dashboard','scripts','tests','alembic'):
        for source in Path(folder).rglob('*.py'):
            ast.parse(source.read_text(encoding='utf-8-sig'),filename=str(source))
