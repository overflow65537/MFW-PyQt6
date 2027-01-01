import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from app.desktop.config_service import ConfigService, initialize_index
from app.desktop.signals import EditorSignals
from app.core.config.repository import ConfigLoadError, JsonConfigRepository


class JsonConfigRepositoryErrorTests(unittest.TestCase):
    def test_failed_save_preserves_both_config_files_and_cleans_up(self):
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = JsonConfigRepository(
                root / "main.json", root / "configs", {"name": "test"}
            )
            initialize_index(repo)
            original = repo.load_main_config()
            repo.save_config("item", {"name": "before"})
            with self.assertRaises(TypeError):
                repo.save_main_config({"bad": object()})
            with patch.object(Path, "replace", side_effect=OSError("busy")):
                with self.assertRaises(OSError):
                    repo.save_config("item", {"name": "after"})
            self.assertEqual(original, repo.load_main_config())
            self.assertEqual({"name": "before"}, repo.load_config("item"))
            self.assertEqual([], list(root.rglob("*.tmp")))

    def test_invalid_json_is_wrapped_with_file_context(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "broken.json"
            path.write_text("{broken", encoding="utf-8")

            with self.assertRaises(ConfigLoadError) as raised:
                JsonConfigRepository._load_json(path)

        self.assertEqual(path, raised.exception.path)
        self.assertIsNotNone(raised.exception.__cause__)

    def test_missing_file_is_wrapped_with_file_context(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "missing.json"

            with self.assertRaises(ConfigLoadError) as raised:
                JsonConfigRepository._load_json(path)

        self.assertEqual(path, raised.exception.path)
        self.assertIsInstance(raised.exception.cause, OSError)


class ConfigServiceErrorBoundaryTests(unittest.TestCase):
    def test_programming_error_from_repository_is_not_swallowed(self):
        repository = Mock(spec=JsonConfigRepository, interface={}, main_config_path=Mock())
        repository.main_config_path.exists.return_value = True
        repository.load_main_config.side_effect = ValueError("invalid repository state")

        with self.assertRaisesRegex(ValueError, "invalid repository state"):
            ConfigService(repository, EditorSignals())


class DesktopConfigRecoveryTests(unittest.TestCase):
    def test_repairs_only_the_reported_active_config(self):
        from app.desktop.coordinator import ServiceCoordinator

        coordinator = ServiceCoordinator.__new__(ServiceCoordinator)
        with tempfile.TemporaryDirectory() as folder:
            repo = coordinator._config_repo = JsonConfigRepository.at(folder)
            coordinator._interface = {
                "resource": [{"name": "res"}],
                "controller": [{"name": "device"}],
            }
            repo.save_main_config(
                {
                    "curr_config_id": "A",
                    "config_list": ["A", "B"],
                    "bundle": {"demo": {"path": "./"}},
                }
            )
            original = repo.main_config_path.read_bytes()
            for key in ("A", "B"):
                repo.save_config(key, {"name": "old " + key, "tasks": [None]})
            for key in ("B", "A"):
                with self.assertRaises(ConfigLoadError) as error:
                    repo.get(key)
                self.assertEqual(
                    key == "A", coordinator._handle_config_load_error(error.exception)
                )
            config = repo.get("A")
            self.assertEqual(("old A", "demo"), (config.name, config.bundle))
            self.assertEqual(
                ["PreTask", "Controller", "Resource", "Post-Action"],
                [task.item_id for task in config.tasks],
            )
            self.assertEqual([None], repo.load_config("B")["tasks"])
            self.assertEqual(original, repo.main_config_path.read_bytes())
            self.assertEqual(1, len(list(repo.configs_dir.glob("A.broken.*.json"))))


if __name__ == "__main__":
    unittest.main()
