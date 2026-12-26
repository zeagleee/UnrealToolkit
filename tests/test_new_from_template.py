"""Engine-free regression tests for scripts/new_from_template.py (N30)."""
import contextlib
import io
import json
import re
import runpy
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch

from support import ROOT, TempDir

SCRIPT = ROOT / "scripts" / "new_from_template.py"


class NewFromTemplateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TempDir()
        self.addCleanup(self.tmp.cleanup)
        self.engine = self.tmp.path / "Fake Engine"
        self.src = self.engine / "Templates" / "TP_Demo"
        self.dest = self.tmp.path / "My Project"
        self.argv = [str(self.engine), "TP_Demo", str(self.dest), "MyGame", "5.8"]
        files = {
            "Config/TemplateDefs.ini": (
                "FoldersToIgnore=Ignored\n"
                'FilesToIgnore="Config/TemplateDefs.ini"\n'
                'FilesToIgnore="Content/%TEMPLATENAME%.txt"\n'
                'SharedContentPacks=(MountName="Shared",DetailLevels=("High"))\n'
            ),
            "Config/DefaultEngine.ini": "[Engine]\nGame=TP_Demo\n",
            "Config/DefaultGame.ini": (
                "[Game]\nProjectID=OLD\nProjectName=First Person Template\n"
            ),
            "Source/TP_Demo/TP_DemoPawn.h": "UCLASS()\nTP_DEMO tp_demo Tp_DeMo\n",
            "Source/TP_Demo/TP_DemoAlpha.h": "UCLASS()\nTP_Demo\n",
            "Source/TP_Demo/TP_DemoPlain.h": "struct TP_DemoPlain {};\n",
            "Source/TP_Demo/TP_DEMO.cpp": "TP_DEMO tp_demo Tp_DeMo\n",
            "Source/TP_Demo/TP_Demo.Build.cs": "TP_Demo tp_demo\n",
            "Source/Other/Keep.h": "TP_Demo\n",
            "Ignored/deep/file.txt": "not copied",
            "Content/TP_Demo.txt": "not copied",
            "Content/TP_DemoAsset.bin": b"\x00TP_Demo\xff",
            "Content/Shared/Local.bin": b"local",
            "TP_Demo.uproject": json.dumps({
                "EngineAssociation": "old",
                "Modules": [{"Name": "TP_Demo", "Type": "Runtime"},
                            {"Name": "Other", "Type": "Editor"}],
                "Description": "TP_Demo",
            }),
        }
        for relative, content in files.items():
            path = self.src / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8-sig")
        pack = self.engine / "Templates/TemplateResources/High/Shared/Content"
        pack.mkdir(parents=True)
        (pack / "Pack.bin").write_bytes(b"pack")

    def load_main(self):
        with patch.object(sys, "argv", ["unrelated.py"]):
            return runpy.run_path(str(SCRIPT))["main"]

    def read(self, relative):
        return (self.dest / relative).read_text(encoding="utf-8")

    def assert_project(self):
        self.assertEqual(self.read("Source/MyGame/MyGamePawn.h"),
                         "UCLASS()\nMYGAME mygame MyGame\n")
        self.assertEqual(self.read("Source/MyGame/MYGAME.cpp"), "MYGAME mygame MyGame\n")
        self.assertEqual(self.read("Source/MyGame/MyGame.Build.cs"), "MyGame mygame\n")
        self.assertEqual(self.read("Source/Other/Keep.h"), "MyGame\n")
        self.assertTrue((self.dest / "Source/MyGame/MyGamePlain.h").is_file())
        self.assertFalse((self.dest / "Source/TP_Demo").exists())
        self.assertFalse((self.dest / "Ignored").exists())
        self.assertFalse((self.dest / "Content/TP_Demo.txt").exists())
        self.assertFalse((self.dest / "Config/TemplateDefs.ini").exists())
        self.assertEqual((self.dest / "Content/TP_DemoAsset.bin").read_bytes(),
                         b"\x00TP_Demo\xff")
        self.assertEqual((self.dest / "Content/Shared/Local.bin").read_bytes(), b"local")
        self.assertEqual((self.dest / "Content/Shared/Pack.bin").read_bytes(), b"pack")
        expected_redirects = [
            '[/Script/Engine.Engine]',
            '+ActiveGameNameRedirects=(OldGameName="/Script/TP_Demo",NewGameName="/Script/MyGame")',
            '+ActiveGameNameRedirects=(OldGameName="TP_Demo",NewGameName="/Script/MyGame")',
            '+ActiveClassRedirects=(OldClassName="TP_DemoAlpha",NewClassName="MyGameAlpha")',
            '+ActiveClassRedirects=(OldClassName="TP_DemoPawn",NewClassName="MyGamePawn")',
        ]
        self.assertEqual(self.read("Config/DefaultEngine.ini").splitlines(),
                         ["[Engine]", "Game=MyGame", "", *expected_redirects])
        game = self.read("Config/DefaultGame.ini")
        project_id = re.search(r"^ProjectID=([0-9A-F]{32})$", game, re.M)
        self.assertIsNotNone(project_id)
        self.assertEqual(uuid.UUID(hex=project_id.group(1)).version, 4)
        self.assertIn("ProjectName=MyGame\n", game)
        self.assertEqual(json.loads(self.read("MyGame.uproject")), {
            "EngineAssociation": "5.8",
            "Modules": [{"Name": "MyGame", "Type": "Runtime"},
                        {"Name": "Other", "Type": "Editor"}],
            "Description": "TP_Demo",
        })
        self.assertTrue((self.dest / "TP_Demo.uproject").is_file())
        self.assertEqual(json.loads((self.src / "TP_Demo.uproject").read_text(
            encoding="utf-8-sig"))["EngineAssociation"], "old")

    def test_import_with_valid_argv_has_no_side_effects(self):
        with patch.object(sys, "argv", [str(SCRIPT), *self.argv]), contextlib.redirect_stdout(io.StringIO()) as out:
            module = runpy.run_path(str(SCRIPT))
        self.assertFalse(self.dest.exists())
        self.assertEqual(out.getvalue(), "")
        self.assertTrue(callable(module["main"]))

    def test_main_generates_project_and_rejects_existing_project(self):
        main = self.load_main()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            main(self.argv)
        self.assertIn("class renames:", out.getvalue())
        self.assertIn("packs: [('Shared', 'High')]", out.getvalue())
        self.assert_project()
        old_id = self.read("Config/DefaultGame.ini")
        with self.assertRaisesRegex(AssertionError, "project already exists"):
            main(self.argv)
        self.assertEqual(self.read("Config/DefaultGame.ini"), old_id)

        second_dest = self.tmp.path / "Second"
        with contextlib.redirect_stdout(io.StringIO()):
            main([self.argv[0], self.argv[1], str(second_dest), "NextGame", "5.7"])
        second_game = (second_dest / "Config/DefaultGame.ini").read_text(encoding="utf-8")
        self.assertNotEqual(re.search(r"^ProjectID=(.*)$", old_id, re.M).group(1),
                            re.search(r"^ProjectID=(.*)$", second_game, re.M).group(1))
        self.assertEqual(json.loads((second_dest / "NextGame.uproject").read_text(
            encoding="utf-8"))["EngineAssociation"], "5.7")
        self.assertIn('NewClassName="NextGamePawn"',
                      (second_dest / "Config/DefaultEngine.ini").read_text(encoding="utf-8"))

    def test_cli_generates_same_project_and_accepts_extra_args(self):
        result = subprocess.run([sys.executable, str(SCRIPT), *self.argv, "unused"],
                                capture_output=True, text=True, check=True)
        self.assertIn("class renames:", result.stdout)
        self.assertIn("packs: [('Shared', 'High')]", result.stdout)
        self.assertEqual(result.stderr, "")
        self.assert_project()
