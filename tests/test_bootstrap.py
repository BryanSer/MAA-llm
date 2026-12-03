import contextlib,io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import bootstrap as b
class BootstrapTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
 def test_download_preview_displays_the_source_pin(self):
  stream=io.StringIO()
  with contextlib.redirect_stdout(stream):
   self.assertEqual(b.main(['download','--game','gf2']),0)
  self.assertEqual(json.loads(stream.getvalue())['commit'], b.PINS['gf2'][2])
 def test_explicit_download_uses_source_fetch(self):
  with patch.object(b,'source_main',return_value=0) as source:
   self.assertEqual(b.main(['download','--game','endfield','--execute']),0)
   source.assert_called_once_with(['fetch','--game','endfield'])
 def test_initialize_preserves_config(self):
  (self.root/'config.example').mkdir();(self.root/'config.example/example.json').write_text('{}')
  with patch.object(b,'PROJECT',self.root):
   self.assertEqual(b.initialize()['created'],['example.json'])
   (self.root/'config.local/example.json').write_text('user-change')
   self.assertEqual(b.initialize()['created'],[])
  self.assertEqual((self.root/'config.local/example.json').read_text(),'user-change')
if __name__=='__main__':unittest.main()
