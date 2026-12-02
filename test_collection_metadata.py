import tempfile
import unittest
from pathlib import Path
from collection_service import create_collection_plan, copy_collection
from run_collection import separate_appledouble

class MetadataTests(unittest.TestCase):
    def test_resource_forks_are_preserved_outside_media_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            roots = [base/'one', base/'two']
            for root in roots:
                root.mkdir()
                (root/'._photo.HEIC').write_bytes(bytes.fromhex('00051607')+b'resource')
            (roots[0]/'photo.HEIC').write_bytes(b'actual-photo')
            (roots[0]/'._real.JPG').write_bytes(b'actual-prefixed-photo')
            plan = separate_appledouble(create_collection_plan(roots, base/'result'))
            self.assertEqual(plan['source_media_files'], 2)
            self.assertEqual(plan['unique_media_files'], 2)
            self.assertEqual(plan['support_files'], 2)
            self.assertEqual(plan['appledouble_metadata_files'], 2)
            plan = separate_appledouble(plan)
            self.assertEqual(plan['source_media_files'], 2)
            self.assertEqual(plan['support_files'], 2)
            self.assertEqual(plan['appledouble_metadata_files'], 2)
            copy_collection(plan)
            self.assertEqual((base/'result'/'._real.JPG').read_bytes(), b'actual-prefixed-photo')
            self.assertFalse((base/'result'/'._photo.HEIC').exists())
            self.assertEqual(len(list((base/'result'/'_metadata').rglob('._photo.HEIC'))), 2)
            for root in roots:
                self.assertTrue((root/'._photo.HEIC').exists())

if __name__ == '__main__':
    unittest.main()
