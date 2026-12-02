# SPDX-License-Identifier: AGPL-3.0-only
"""A successful distill completion must not raise: `classification` belongs to DistillCandidateCompleteRequest."""
import unittest
from unittest import mock

import test_search as ts          # loads server.py with its stubs, once

server = ts.srv


class _Cur:
    def __init__(self):
        self.sql, self.args = [], []
        self.rowcount = 1

    def execute(self, sql, args=None):
        self.sql.append(sql)
        self.args.append(args)

    def fetchone(self):
        return None

    def close(self):
        pass


class _Conn:
    def __init__(self):
        self.cur = _Cur()
        self.committed = False

    def cursor(self, *a, **k):
        return self.cur

    def commit(self):
        self.committed = True

    def close(self):
        pass


class DistillCompleteTest(unittest.TestCase):
    def test_request_model_carries_classification(self):
        r = server.DistillCandidateCompleteRequest(success=True, classification={"decision": "skip"})
        self.assertEqual(r.classification, {"decision": "skip"})
        self.assertIsNone(server.DistillCandidateCompleteRequest(success=True).classification)

    def test_success_with_and_without_classification_does_not_raise(self):
        for cls in (None, {"doc_type": "invoice", "subject": "self", "author": "other", "mode": "declarative",
                           "decision": "extract", "confidence": 0.9}):
            conn = _Conn()
            with mock.patch.object(server, "get_conn", return_value=conn), \
                 mock.patch.object(server.psycopg2.extras, "Json", create=True, side_effect=lambda x: x):
                server.complete_distill_candidate("1", server.DistillCandidateCompleteRequest(
                    success=True, classification=cls), act=None)
            self.assertTrue(conn.committed)
            args = conn.cur.args[0]
            self.assertEqual(bool(cls), args[-2])          # classified_at flag
            if cls:
                self.assertEqual("invoice", args[0])


if __name__ == "__main__":
    unittest.main()
