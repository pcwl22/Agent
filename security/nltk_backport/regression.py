"""Executable tests of real model file sinks; ML computation alone is stubbed.

Run with ``python -m unittest security.nltk_backport.regression -q``. The six
advisory regressions also run against the original 3.10.3 tree to prove failure.
No model download, external tool, network call or optional ML dependency is used.
"""
from contextlib import ExitStack, redirect_stdout
import io
import os
from pathlib import Path
import pickle
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
import nltk.data
from nltk import pathsec
from nltk.classify.maxent import load_maxent_params, save_maxent_params
from nltk.parse import transitionparser as tp
from nltk.tag.perceptron import AveragedPerceptron, PerceptronTagger


class ModelPathSecurity(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="nltk_allowed_")))
        # HOME is outside NLTK's default private temp roots on Windows and macOS.
        self.outside = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix=".nltk_denied_", dir=Path.home())))
        for name, value in (("ENFORCE", True), ("_ALLOWED_ROOTS_CACHE", None), ("_LAST_DATA_PATHS", None)):
            self.stack.enter_context(patch.object(pathsec, name, value))
        self.stack.enter_context(patch.object(nltk.data, "path", [str(self.root)]))
        self.stack.enter_context(patch.object(nltk.data, "_STAGING_TEMPDIR", None, create=True))
        self.stack.enter_context(redirect_stdout(io.StringIO()))
        with self.assertRaises(PermissionError):
            pathsec.open(str(self.outside / "negative-control"), "w")

    def train_to(self, path):
        parser = tp.TransitionParser(tp.TransitionParser.ARC_STANDARD)
        matrix = MagicMock()
        def save_stub(model, stream):
            with stream:
                stream.write(pickle.dumps({"model": "trained"}))
        # Preserve the real public train method, temporary file and pickle sink.
        with patch.object(parser, "_create_training_examples_arc_std"), \
             patch.object(tp, "load_svmlight_file", return_value=(matrix, [1]), create=True), \
             patch.object(tp, "svm", SimpleNamespace(SVC=lambda **kwargs: SimpleNamespace(fit=lambda *args: None)), create=True), \
             patch.object(tp.pickle, "dump", side_effect=save_stub):
            parser.train([], str(path), verbose=False)

    def test_advisory_transition_train(self):
        target = self.outside / "parser.pickle"
        with self.assertRaises(PermissionError):
            self.train_to(target)
        self.assertFalse(target.exists())

    def test_advisory_transition_parse(self):
        target = self.outside / "parser.pickle"
        target.write_bytes(pickle.dumps({"model": "outside"}))
        with patch.object(tp, "allowlisted_pickle_load", wraps=tp.allowlisted_pickle_load) as loader:
            with self.assertRaises(PermissionError):
                tp.TransitionParser(tp.TransitionParser.ARC_STANDARD).parse([], str(target))
            loader.assert_not_called()

    def test_advisory_averaged_save(self):
        target = self.outside / "averaged.json"
        with self.assertRaises(PermissionError):
            AveragedPerceptron({"bias": {"NN": 1.0}}).save(str(target))
        self.assertFalse(target.exists())

    def test_advisory_averaged_load(self):
        target = self.outside / "averaged.json"
        target.write_text('{"bias":{"NN":1.0}}', encoding="utf-8")
        model = AveragedPerceptron()
        with self.assertRaises(PermissionError):
            model.load(str(target))
        self.assertEqual(model.weights, {})

    def test_advisory_tagger_save(self):
        target = self.outside / "tagger"
        with self.assertRaises(PermissionError):
            PerceptronTagger(load=False).save_to_json(loc=str(target))
        self.assertFalse(target.exists())

    def test_advisory_maxent_save(self):
        target = self.outside / "maxent"
        with self.assertRaises(PermissionError):
            save_maxent_params(np.array([0.1]), {}, ["NN"], {}, tab_dir=str(target))
        self.assertFalse(target.exists())

    def test_benign_round_trips(self):
        target = self.root / "averaged.json"
        original = AveragedPerceptron({"bias": {"NN": 1.0}})
        original.save(target)
        restored = AveragedPerceptron()
        restored.load(target)
        self.assertEqual(restored.weights, original.weights)
        tagger = PerceptronTagger(load=False)
        tagger.train([[('dog', 'NN'), ('runs', 'VB')]], nr_iter=1)
        tagger.save_to_json(lang="eng")
        restored_tagger = PerceptronTagger(load=False)
        restored_tagger.load_from_json(lang="eng", loc=tagger.save_dir)
        self.assertEqual(restored_tagger.tag(['dog', 'runs']), tagger.tag(['dog', 'runs']))
        saved = save_maxent_params(np.array([0.1]), {}, ["NN"], {})
        weights, _, labels, _ = load_maxent_params(nltk.data.FileSystemPathPointer(saved))
        self.assertEqual(weights.tolist(), [0.1])
        self.assertEqual(labels, ["NN"])
        self.assertTrue(Path(saved).is_relative_to(self.root))
        self.train_to(self.root / "parser.pickle")
        self.assertEqual(tp.TransitionParser(tp.TransitionParser.ARC_STANDARD).parse([], str(self.root / "parser.pickle")), [])

    def test_staging_is_private_and_in_root(self):
        first = nltk.data.make_staging_dir()
        second = nltk.data.make_staging_dir()
        self.assertNotEqual(first, second)
        for directory in (first, second, nltk.data.staging_tempdir()):
            self.assertTrue(Path(directory).is_relative_to(self.root))
            if os.name == "posix":
                self.assertEqual(os.stat(directory).st_mode & 0o777, 0o700)
        for bad in ("../escape", "..\\escape", "\0"):
            with self.subTest(prefix=bad), self.assertRaises(ValueError):
                nltk.data.make_staging_dir(prefix=bad)

    def test_tagger_filename_traversal(self):
        for language in ("../escape", "..\\escape", "\0", ".."):
            with self.subTest(language=language), self.assertRaises(ValueError):
                PerceptronTagger(load=False).save_to_json(lang=language, loc=str(self.root / "tagger"))
        self.assertFalse((self.root / "tagger").exists())

    def test_url_shaped_paths(self):
        for path in ("http://../../etc/passwd", "file://../../etc/passwd", "   "):
            with self.subTest(path=path), self.assertRaises((PermissionError, ValueError)):
                AveragedPerceptron().save(path)

    def test_hardlink_does_not_truncate_outside_file(self):
        target = self.outside / "preserve.txt"
        target.write_bytes(b"must survive")
        link = self.root / "alias.json"
        try:
            os.link(target, link)
        except OSError as exc:
            self.skipTest(f"Hardlinks unavailable: {exc}")
        with self.assertRaises(PermissionError):
            AveragedPerceptron().save(str(link))
        self.assertEqual(target.read_bytes(), b"must survive")
        tagger = PerceptronTagger(load=False)
        directory = self.root / "tagger"
        directory.mkdir(mode=0o700)
        os.link(target, directory / tagger.param_files("eng")[0])
        with self.assertRaises(PermissionError):
            tagger.save_to_json(lang="eng", loc=str(directory))
        self.assertEqual(target.read_bytes(), b"must survive")

    @unittest.skipUnless(os.name == "posix", "POSIX symlink and FIFO guard")
    def test_symlink_and_fifo_are_refused(self):
        target = self.outside / "preserve.json"
        target.write_bytes(b"must survive")
        link = self.root / "alias"
        link.symlink_to(target)
        with self.assertRaises(PermissionError):
            AveragedPerceptron().save(str(link))
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        with self.assertRaises(PermissionError):
            AveragedPerceptron().load(str(fifo))
        tagger = PerceptronTagger(load=False)
        directory = self.root / "tagger"
        directory.mkdir(mode=0o700)
        os.mkfifo(directory / tagger.param_files("eng")[0])
        with self.assertRaises(PermissionError):
            tagger.save_to_json(lang="eng", loc=str(directory))
        self.assertEqual(target.read_bytes(), b"must survive")

    def test_pickle_gadget_is_rejected_before_io(self):
        from nltk.picklesec import AllowlistUnpickler
        for module, name in (("numpy.lib.format", "open_memmap"), ("os", "system"), ("numpy", "load")):
            with self.subTest(module=module, name=name), self.assertRaises(pickle.UnpicklingError):
                AllowlistUnpickler(io.BytesIO(), allowed_modules=tp._MODEL_ALLOWED_MODULES, allowed_globals=tp._MODEL_ALLOWED_GLOBALS).find_class(module, name)
        self.assertEqual(tp._MODEL_ALLOWED_MODULES, ())

    def test_native_and_external_model_paths_are_guarded(self):
        from nltk.tag import crf, hunpos, stanford
        target = self.outside / "native-model"
        target.write_bytes(b"not a model")
        tagger = object.__new__(crf.CRFTagger)
        tagger._tagger = MagicMock()
        with self.assertRaises(PermissionError):
            tagger.set_model_file(str(target))
        tagger._tagger.open.assert_not_called()
        with patch.object(hunpos, "find_binary", return_value="unused"), \
             patch.object(hunpos, "find_file", return_value=str(target)), \
             patch.object(hunpos, "Popen") as spawn:
            with self.assertRaises(PermissionError):
                hunpos.HunposTagger(str(target))
            spawn.assert_not_called()
        tagger = object.__new__(stanford.StanfordPOSTagger)
        tagger._stanford_model, tagger._stanford_jar = str(target), "unused.jar"
        tagger._encoding, tagger.java_options = "utf8", "-mx1000m"
        with patch.object(stanford, "java") as spawn:
            with self.assertRaises(PermissionError):
                tagger.tag_sents([["dog"]])
            spawn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
