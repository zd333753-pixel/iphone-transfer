import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from purge_verified import purge,prepare

class PurgeTests(unittest.TestCase):
    def fixture(self,base):
        root=base/'approved';root.mkdir();keeper=base/'original.JPG';keeper.write_bytes(b'same');target=root/'duplicate.JPG';target.write_bytes(b'same')
        digest=hashlib.sha256(b'same').hexdigest();row=dict(source=str(base/'old.JPG'),destination=str(target),keeper=str(keeper),size=4,sha256=digest,state='moved')
        journal=root/'restore.json';journal.write_text(json.dumps(dict(finished=1,moves=[row])))
        audit=root/'independent-verification.json';audit.write_text(json.dumps(dict(status='passed',failures=[],verified_files=1,journal=str(journal),records=[row])))
        return root,keeper,target,journal,audit
    def test_only_approved_copy_is_deleted_and_restore_journal_is_marked(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder));extra=root/'unlisted.JPG';extra.write_bytes(b'keep')
            result=purge(journal,audit,root,execute=True)
            self.assertEqual(result['deleted_files'],1);self.assertFalse(target.exists());self.assertEqual(keeper.read_bytes(),b'same');self.assertTrue(extra.exists())
            self.assertEqual(json.loads(journal.read_text())['moves'][0]['state'],'purged')
            self.assertTrue((root/'restore-before-purge.json').exists())
    def test_changed_main_copy_preserves_redundant_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder));keeper.write_bytes(b'else')
            result=purge(journal,audit,root,execute=True)
            self.assertEqual(result['status'],'attention');self.assertEqual(target.read_bytes(),b'same');self.assertEqual(result['deleted_files'],0)
    def test_changed_redundant_copy_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder));target.write_bytes(b'else')
            result=purge(journal,audit,root,execute=True)
            self.assertEqual(result['status'],'attention');self.assertEqual(target.read_bytes(),b'else')
    def test_outside_target_is_rejected_before_delete(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);root,keeper,target,journal,audit=self.fixture(base)
            outside=base/'outside.JPG';outside.write_bytes(b'same');r=json.loads(journal.read_text());r['moves'][0]['destination']=str(outside);journal.write_text(json.dumps(r))
            with self.assertRaises(ValueError):purge(journal,audit,root,execute=True)
            self.assertTrue(outside.exists());self.assertTrue(target.exists())
    def test_keeper_in_purge_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder));r=json.loads(journal.read_text());r['moves'][0]['keeper']=str(target);journal.write_text(json.dumps(r))
            with self.assertRaises(ValueError):purge(journal,audit,root,execute=True)
            self.assertTrue(target.exists())
    def test_resume_requires_durable_ledger_and_does_not_delete_again(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder));purge(journal,audit,root,execute=True)
            result=purge(journal,audit,root,execute=True)
            self.assertEqual(result['deleted_files'],0);self.assertEqual(result['already_deleted'],1);self.assertEqual(keeper.read_bytes(),b'same')
    def test_preview_does_not_remove_or_create_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder));before=set(root.iterdir())
            result=purge(journal,audit,root)
            self.assertEqual(result['status'],'ready');self.assertEqual(before,set(root.iterdir()));self.assertTrue(target.exists())
    def test_interrupted_final_append_can_resume_from_durable_plan(self):
        with tempfile.TemporaryDirectory() as folder:
            root,keeper,target,journal,audit=self.fixture(Path(folder))
            record=json.loads(journal.read_text())['moves'][0];record.update(state='planned',time=1)
            (root/'purge-ledger.jsonl').write_bytes((json.dumps(record)+'\n').encode()+b'{\"state\":\"purged\",')
            target.unlink()
            result=purge(journal,audit,root,execute=True)
            self.assertEqual(result['status'],'complete');self.assertEqual(result['already_deleted'],1);self.assertEqual(keeper.read_bytes(),b'same')

if __name__=='__main__':unittest.main()
