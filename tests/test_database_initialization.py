import unittest
from unittest.mock import MagicMock, patch

from init_db import SCHEMA_INIT_LOCK_ID, initialize_database


class DatabaseInitializationTests(unittest.TestCase):
    def test_schema_creation_runs_after_advisory_lock_in_same_transaction(self):
        events = []
        connection = MagicMock()
        result = MagicMock()
        result.all.return_value = []
        connection.execute.side_effect = lambda statement, *args, **kwargs: (
            events.append(("execute", statement)) or result
        )
        transaction = MagicMock()
        transaction.__enter__.return_value = connection
        metadata = MagicMock()
        metadata.create_all.side_effect = lambda bind: events.append(("create_all", bind))

        with (
            patch("init_db.engine.begin", return_value=transaction),
            patch("init_db.Base.metadata", metadata),
        ):
            initialize_database()

        self.assertEqual(str(events[0][1]), "SELECT pg_advisory_xact_lock(:lock_id)")
        self.assertEqual(
            connection.execute.call_args_list[0].args[1],
            {"lock_id": SCHEMA_INIT_LOCK_ID},
        )
        self.assertEqual(events[1], ("create_all", connection))
        transaction.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
