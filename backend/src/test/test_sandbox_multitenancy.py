"""多实例归属租约：同一用户同一时刻只允许一个实例持有沙箱。

不依赖 MongoDB 和 Docker：用一个内存 FakeCache 复刻唯一索引 + 过期语义，
再把 sandbox_manager 的模块级 `_collection` 换掉。
"""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from pymongo.errors import DuplicateKeyError

from src.agent.backends import sandbox_manager as sm


class FakeCache:
    """只实现租约用到的 4 个操作；upsert 撞唯一索引时抛 DuplicateKeyError。"""

    def __init__(self):
        self.docs = {}

    def create_index(self, *args, **kwargs):
        pass

    def find_one(self, filt, *args, **kwargs):
        return self.docs.get(filt["user_id"])

    def find_one_and_update(self, filt, update, upsert=False, **kwargs):
        user_id = filt["user_id"]
        now = filt["$or"][0]["lease_until"]["$lt"]
        doc = self.docs.get(user_id)

        if doc is not None:
            held_by_other = doc.get("owner") not in (None, sm.INSTANCE_ID)
            if held_by_other and doc.get("lease_until", now) >= now:
                if not upsert:
                    return None
                raise DuplicateKeyError("E11000 duplicate key: user_id")

        doc = doc or {"user_id": user_id, **update.get("$setOnInsert", {})}
        doc.update(update["$set"])
        self.docs[user_id] = doc
        return doc

    def update_one(self, filt, update):
        doc = self.docs.get(filt["user_id"])
        if doc is None or doc.get("owner") != filt.get("owner"):
            return
        doc.update(update.get("$set", {}))

    def delete_one(self, filt):
        self.docs.pop(filt["user_id"], None)


class LeaseTests(unittest.TestCase):
    def setUp(self):
        self.cache = FakeCache()
        patcher = patch.multiple(
            sm,
            _collection=self.cache,
            _indexes_ready=True,
            _DOCKER_ENABLED=True,
            mongo_available=lambda _uri: True,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manager = sm.SandboxManager()
        self.manager._entries.clear()
        self.manager._user_map.clear()

    def test_first_instance_acquires(self):
        self.assertTrue(self.manager._claim_lease("alice"))
        self.assertEqual(self.cache.docs["alice"]["owner"], sm.INSTANCE_ID)

    def test_other_instance_owns_unexpired_lease(self):
        self.cache.docs["alice"] = {
            "user_id": "alice",
            "owner": "other-instance",
            "lease_until": datetime.now() + timedelta(seconds=60),
            "container_name": "c1",
        }
        self.assertFalse(self.manager._claim_lease("alice"))
        self.assertEqual(self.cache.docs["alice"]["owner"], "other-instance")

    def test_expired_lease_can_be_taken_over(self):
        self.cache.docs["alice"] = {
            "user_id": "alice",
            "owner": "dead-instance",
            "lease_until": datetime.now() - timedelta(seconds=1),
            "container_name": "c1",
        }
        self.assertTrue(self.manager._claim_lease("alice"))
        self.assertEqual(self.cache.docs["alice"]["owner"], sm.INSTANCE_ID)

    def test_get_sandbox_refuses_while_other_instance_runs(self):
        self.cache.docs["alice"] = {
            "user_id": "alice",
            "owner": "other-instance",
            "lease_until": datetime.now() + timedelta(seconds=60),
            "container_name": "c1",
        }
        with patch.object(sm, "LEASE_WAIT_SECONDS", 0):
            with self.assertRaises(RuntimeError):
                self.manager.get_sandbox("alice")

    def test_release_frees_lease_for_other_instance(self):
        self.manager._claim_lease("alice")
        self.manager.release_lease("alice")
        self.assertLess(self.cache.docs["alice"]["lease_until"], datetime.now())

    def test_no_mongo_refuses_to_arbitrate_outside_fallback_mode(self):
        with patch.multiple(
            sm, _collection=None, mongo_available=lambda _uri: False
        ), patch.dict("os.environ", {"STORAGE_ALLOW_LOCAL_FALLBACK": "false"}):
            with self.assertRaises(RuntimeError):
                self.manager._claim_lease("alice")

    def test_no_mongo_allows_single_process_fallback_mode(self):
        with patch.multiple(
            sm, _collection=None, mongo_available=lambda _uri: False
        ), patch.dict("os.environ", {"STORAGE_ALLOW_LOCAL_FALLBACK": "true"}):
            self.assertTrue(self.manager._claim_lease("alice"))


if __name__ == "__main__":
    unittest.main()
