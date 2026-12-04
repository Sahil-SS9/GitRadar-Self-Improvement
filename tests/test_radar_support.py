"""The pytest stand-ins in ``radar_support`` must never hide a test.

The ported contract tests run through ``radar_support.suite``. If it dropped a
test, passed a failing one or swallowed an unknown fixture, a contract could
stop being checked with no sign of it. These tests pin that it does not.
"""

import contextlib
import io
import os
import sys
import unittest

import radar_support as support
from radar_support import pytest


def run(namespace):
    """Run a synthetic module namespace; return (suite, result)."""
    namespace.setdefault("__name__", "synthetic_module")
    built = support.suite(namespace)
    result = unittest.TestResult()
    built.run(result)
    return built, result


class CollectionTests(unittest.TestCase):
    def test_every_test_function_becomes_a_case(self):
        def test_a():
            pass

        def test_b():
            pass

        def helper():
            raise AssertionError("not a test")

        built, result = run({"test_a": test_a, "test_b": test_b, "helper": helper})
        self.assertEqual(built.countTestCases(), 2)
        self.assertEqual(result.testsRun, 2)
        self.assertTrue(result.wasSuccessful())

    def test_parametrize_expands_one_case_per_value(self):
        seen = []

        @pytest.mark.parametrize("outcome", ["x", "y", "z"])
        def test_p(outcome):
            seen.append(outcome)

        built, result = run({"test_p": test_p})
        self.assertEqual(built.countTestCases(), 3)
        self.assertEqual(seen, ["x", "y", "z"])
        self.assertTrue(result.wasSuccessful())

    def test_stacked_parametrize_multiplies(self):
        seen = []

        @pytest.mark.parametrize("a", [1, 2])
        @pytest.mark.parametrize("b", ["p", "q", "r"])
        def test_p(a, b):
            seen.append((a, b))

        built, _ = run({"test_p": test_p})
        self.assertEqual(built.countTestCases(), 6)
        self.assertEqual(len(set(seen)), 6)

    def test_case_ids_name_the_module_function_and_parameter(self):
        @pytest.mark.parametrize("v", ["a", "b"])
        def test_p(v):
            pass

        # Read the ids before running: a TestSuite empties itself as it runs.
        built = support.suite({"__name__": "test_radar_demo", "test_p": test_p})
        self.assertEqual([t.id() for t in built], ["test_radar_demo.test_p[a]", "test_radar_demo.test_p[b]"])


class OutcomeTests(unittest.TestCase):
    def test_a_failing_function_fails_the_case(self):
        def test_bad():
            assert 1 == 2, "deliberate"

        _, result = run({"test_bad": test_bad})
        self.assertEqual(len(result.failures), 1)
        self.assertFalse(result.wasSuccessful())

    def test_an_error_inside_a_function_is_an_error_not_a_pass(self):
        def test_boom():
            raise RuntimeError("boom")

        _, result = run({"test_boom": test_boom})
        self.assertEqual(len(result.errors), 1)

    def test_one_failing_parameter_does_not_hide_the_others(self):
        @pytest.mark.parametrize("n", [1, 2, 3])
        def test_p(n):
            assert n != 2

        _, result = run({"test_p": test_p})
        self.assertEqual(result.testsRun, 3)
        self.assertEqual(len(result.failures), 1)

    def test_an_unknown_fixture_is_an_error_not_a_skip(self):
        def test_needs(no_such_fixture):
            pass

        _, result = run({"test_needs": test_needs})
        self.assertEqual(len(result.errors), 1)
        self.assertIn("no_such_fixture", result.errors[0][1])

    def test_skip_is_reported_as_a_skip(self):
        def test_s():
            pytest.skip("not here")

        _, result = run({"test_s": test_s})
        self.assertEqual(len(result.skipped), 1)

    def test_yield_fixtures_are_refused_up_front(self):
        with self.assertRaises(TypeError):

            @pytest.fixture()
            def gen():
                yield 1


class FixtureTests(unittest.TestCase):
    def test_a_fixture_value_reaches_the_test(self):
        got = []

        @pytest.fixture()
        def thing():
            return 42

        def test_t(thing):
            got.append(thing)

        run({"thing": thing, "test_t": test_t})
        self.assertEqual(got, [42])

    def test_fixtures_can_depend_on_fixtures_and_are_shared_within_a_test(self):
        got = []

        @pytest.fixture()
        def base():
            return object()

        @pytest.fixture()
        def derived(base):
            return base

        def test_t(base, derived):
            got.append(base is derived)

        run({"base": base, "derived": derived, "test_t": test_t})
        self.assertEqual(got, [True])

    def test_each_test_gets_a_fresh_fixture(self):
        made = []

        @pytest.fixture()
        def fresh():
            made.append(object())
            return made[-1]

        def test_one(fresh):
            pass

        def test_two(fresh):
            pass

        run({"fresh": fresh, "test_one": test_one, "test_two": test_two})
        self.assertEqual(len(made), 2)

    def test_parameters_are_passed_as_arguments(self):
        got = []

        @pytest.mark.parametrize("a,b", [(1, 2), (3, 4)])
        def test_p(a, b):
            got.append((a, b))

        run({"test_p": test_p})
        self.assertEqual(got, [(1, 2), (3, 4)])


class OutputCaptureTests(unittest.TestCase):
    """pytest hides what a passing test prints and shows it for a failing one."""

    def run_capturing_real_streams(self, namespace):
        real_out, real_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(real_out), contextlib.redirect_stderr(real_err):
            _, result = run(namespace)
        return result, real_out.getvalue() + real_err.getvalue()

    def test_a_passing_test_prints_nothing(self):
        def test_noisy():
            print("to stdout")
            print("to stderr", file=sys.stderr)

        result, shown = self.run_capturing_real_streams({"test_noisy": test_noisy})
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(shown, "")

    def test_a_failing_test_shows_what_it_printed(self):
        def test_noisy_and_bad():
            print("clue on stdout")
            print("clue on stderr", file=sys.stderr)
            assert False, "deliberate"

        result, shown = self.run_capturing_real_streams({"test_noisy_and_bad": test_noisy_and_bad})
        self.assertEqual(len(result.failures), 1)
        self.assertIn("clue on stdout", shown)
        self.assertIn("clue on stderr", shown)

    def test_a_test_that_redirects_its_own_output_still_works(self):
        seen = []

        def test_inner():
            inner = io.StringIO()
            with contextlib.redirect_stdout(inner):
                print("inner")
            seen.append(inner.getvalue())

        result, _ = self.run_capturing_real_streams({"test_inner": test_inner})
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(seen, ["inner\n"])


class MonkeyPatchTests(unittest.TestCase):
    def test_setattr_is_undone_when_the_test_ends(self):
        class Box:
            value = "original"

        def test_t(monkeypatch):
            monkeypatch.setattr(Box, "value", "patched")
            assert Box.value == "patched"

        _, result = run({"test_t": test_t})
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertEqual(Box.value, "original")

    def test_setattr_of_a_missing_name_raises_unless_told_not_to(self):
        class Box:
            pass

        def test_t(monkeypatch):
            monkeypatch.setattr(Box, "absent", 1)

        _, result = run({"test_t": test_t})
        self.assertEqual(len(result.errors), 1)

    def test_env_changes_are_undone(self):
        name = "GITRADAR_TEST_ENV_PROBE"
        os.environ.pop(name, None)
        os.environ["GITRADAR_TEST_ENV_KEPT"] = "keep"
        self.addCleanup(os.environ.pop, "GITRADAR_TEST_ENV_KEPT", None)

        def test_t(monkeypatch):
            monkeypatch.setenv(name, "set")
            monkeypatch.delenv("GITRADAR_TEST_ENV_KEPT")
            assert os.environ[name] == "set"
            assert "GITRADAR_TEST_ENV_KEPT" not in os.environ

        _, result = run({"test_t": test_t})
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertNotIn(name, os.environ)
        self.assertEqual(os.environ["GITRADAR_TEST_ENV_KEPT"], "keep")

    def test_delenv_raising_false_ignores_an_absent_variable(self):
        os.environ.pop("GITRADAR_TEST_ENV_ABSENT", None)

        def test_t(monkeypatch):
            monkeypatch.delenv("GITRADAR_TEST_ENV_ABSENT", raising=False)

        _, result = run({"test_t": test_t})
        self.assertTrue(result.wasSuccessful())


class MonkeyPatchContextTests(unittest.TestCase):
    """``pytest.MonkeyPatch.context()``: a patch scope that ends with the ``with`` block."""

    def test_the_patch_ends_when_the_block_ends_not_when_the_test_ends(self):
        class Box:
            value = "original"

        inside, after = [], []

        def test_t():
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(Box, "value", "patched")
                inside.append(Box.value)
            after.append(Box.value)

        _, result = run({"test_t": test_t})
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertEqual(inside, ["patched"])
        self.assertEqual(after, ["original"], "the patch outlived its with block")

    def test_the_patch_is_undone_when_the_block_raises(self):
        class Box:
            value = "original"

        with self.assertRaises(RuntimeError):
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(Box, "value", "patched")
                raise RuntimeError("boom")
        self.assertEqual(Box.value, "original")

    def test_environment_changes_are_undone_at_the_end_of_the_block(self):
        name = "GITRADAR_TEST_CTX_ENV"
        os.environ.pop(name, None)
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv(name, "set")
            self.assertEqual(os.environ[name], "set")
        self.assertNotIn(name, os.environ)

    def test_patches_in_nested_blocks_unwind_in_order(self):
        class Box:
            value = 0

        with pytest.MonkeyPatch.context() as outer:
            outer.setattr(Box, "value", 1)
            with pytest.MonkeyPatch.context() as inner:
                inner.setattr(Box, "value", 2)
                self.assertEqual(Box.value, 2)
            self.assertEqual(Box.value, 1)
        self.assertEqual(Box.value, 0)

    def test_the_class_is_reachable_as_pytest_dot_monkeypatch(self):
        self.assertIs(pytest.MonkeyPatch, support.MonkeyPatch)


class TmpPathTests(unittest.TestCase):
    def test_tmp_path_is_a_real_folder_removed_afterwards(self):
        seen = []

        def test_t(tmp_path):
            assert tmp_path.is_dir()
            (tmp_path / "f.txt").write_text("x")
            seen.append(tmp_path)

        _, result = run({"test_t": test_t})
        self.assertTrue(result.wasSuccessful())
        self.assertFalse(seen[0].exists(), "the folder outlived its test")


class RaisesTests(unittest.TestCase):
    def test_passes_when_the_expected_error_is_raised(self):
        with pytest.raises(ValueError) as caught:
            raise ValueError("bad value")
        self.assertIn("bad value", str(caught.value))

    def test_fails_when_nothing_is_raised(self):
        with self.assertRaises(AssertionError):
            with pytest.raises(ValueError):
                pass

    def test_a_different_error_propagates(self):
        with self.assertRaises(KeyError):
            with pytest.raises(ValueError):
                raise KeyError("other")

    def test_match_is_checked(self):
        with self.assertRaises(AssertionError):
            with pytest.raises(ValueError, match="needle"):
                raise ValueError("haystack")


class LoadRadarTests(unittest.TestCase):
    def test_loads_isolated_with_generic_settings_and_cleans_up(self):
        seen = []

        def test_t():
            module = support.load_radar("support_probe")
            seen.append(module._isolated_root)
            assert os.path.isdir(module._isolated_root)
            assert module.USER_AGENT == "GitRadar/1.0"

        _, result = run({"test_t": test_t})
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertFalse(os.path.exists(seen[0]), "state folder outlived the test")

    def test_the_checkout_is_never_the_state_folder(self):
        module = support.load_radar("support_probe_paths")
        self.addCleanup(__import__("shutil").rmtree, module._isolated_root, True)
        for attr in ("CACHE_FILE", "OUTPUT_FILE", "METRICS_FILE"):
            self.assertTrue(
                os.path.realpath(getattr(module, attr)).startswith(os.path.realpath(module._isolated_root)), attr
            )


if __name__ == "__main__":
    unittest.main()
