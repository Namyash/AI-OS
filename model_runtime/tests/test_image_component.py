"""The image component of the engine for AI models (os/llm) and the recipe it is compiled with (os/build/Dockerfile).

Nothing here compiles or boots anything. These are the promises of docs/architecture/LOCAL_AI_DESIGN.md that a small
edit could break without anyone noticing: a checksum that is gone, an option that opens a door, a folder the engine
can write to. That the locks really hold is shown by model_runtime/tests/integration/run.sh and on the booted image.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path, PurePosixPath

from tests.security.test_systemd_units import Unit, parse_unit

REPO = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO / "os" / "build" / "Dockerfile"
BUILD_SCRIPT = REPO / "os" / "build" / "in-container-build.sh"
DESIGN = REPO / "docs" / "architecture" / "LOCAL_AI_DESIGN.md"
COMPONENT = REPO / "os" / "llm"
UNIT = COMPONENT / "rootfs" / "etc" / "systemd" / "system" / "pai-llm.service"
MODELS_FOLDER = COMPONENT / "rootfs" / "usr" / "lib" / "tmpfiles.d" / "pai-models.conf"
HOOK = COMPONENT / "hooks" / "0500-enable-pai-llm.hook.chroot"
BACKEND_UNIT = REPO / "os" / "systemd" / "rootfs" / "etc" / "systemd" / "system" / "pai-backend.service"


# ---------------------------------------------------------------------------------------------- the recipe
def engine_stage() -> list[str]:
    """The instructions of the stage that compiles the engine, one string each, without the comments."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    stage = text[text.index(" AS engine\n") :]
    stage = stage[stage.index("\n") + 1 : stage.index("\nFROM ")]
    lines = [line for line in stage.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    return "\n".join(lines).replace("\\\n", " ").splitlines()


def recipe_values() -> dict[str, str]:
    """ARG name -> value: the version, its checksum and its commit."""
    return dict(line.removeprefix("ARG ").split("=", 1) for line in engine_stage() if line.startswith("ARG "))


def build_options() -> dict[str, str]:
    return dict(re.findall(r"-D([A-Z][A-Z_]+)=(\S+)", " ".join(engine_stage())))


def test_the_source_comes_from_the_project_itself_and_is_compared_with_a_known_checksum() -> None:
    (download,) = [line for line in engine_stage() if line.startswith(("ADD ", "COPY "))]
    assert download.split()[1] == "--checksum=sha256:${LLAMA_SHA256}"
    source = "https://github.com/ggml-org/llama.cpp/archive/refs/tags/v${LLAMA_VERSION}.tar.gz"
    assert download.split()[2] == source, "one fixed version, not a branch that moves"
    assert re.fullmatch(r"[0-9a-f]{64}", recipe_values()["LLAMA_SHA256"])


def test_nothing_can_be_downloaded_while_the_engine_is_compiled() -> None:
    stage = engine_stage()
    download = next(index for index, line in enumerate(stage) if line.startswith("ADD "))
    after = [line for line in stage[download:] if line.startswith("RUN ")]
    assert len(after) >= 2
    assert all(line.startswith("RUN --network=none ") for line in after)
    (before,) = [line for line in stage[:download] if line.startswith("RUN ")]
    assert "apt-get install" in before and not re.search(r"\b(curl|wget|git|pip|npm)\b", before)


def test_the_parts_that_connect_download_or_show_a_page_of_their_own_are_left_out() -> None:
    left_out = ("LLAMA_BUILD_UI", "LLAMA_USE_PREBUILT_UI", "LLAMA_CONNECT", "LLAMA_OPENSSL", "LLAMA_BUILD_APP")
    assert {name: build_options().get(name) for name in left_out} == dict.fromkeys(left_out, "OFF")


def test_the_engine_is_made_for_every_processor_and_not_for_the_one_that_compiles_it() -> None:
    options = build_options()
    assert options["GGML_NATIVE"] == "OFF"
    assert options["GGML_CPU_ALL_VARIANTS"] == options["GGML_BACKEND_DL"] == "ON"
    # Without any part the engine still starts and answers, but can load no model; without some, nobody would notice.
    assert '[ "$(ls /engine/libggml-cpu-*.so | wc -l)" -ge 14 ]' in engine_stage()[-1]


def test_the_engine_is_hardened_because_it_reads_files_of_strangers() -> None:
    recipe = " ".join(engine_stage())
    assert "DEB_BUILD_MAINT_OPTIONS=hardening=+all" in recipe
    assert "-D_GLIBCXX_ASSERTIONS" in recipe
    assert 'eval "$(dpkg-buildflags --export=sh)"' in recipe, "the options above do nothing until this passes them on"
    # cmake reads CFLAGS and CXXFLAGS, but not CPPFLAGS, where two of the checks are. They were lost that way once,
    # without a word, so the recipe looks for them in what came out and stops when they are not there.
    for flags in ("CFLAGS", "CXXFLAGS"):
        assert f'{flags}="${flags} $CPPFLAGS"' in recipe
    # "$": the names of these functions end in _chk; __stack_chk_fail, which is always there, only has it inside.
    assert "for check in '_chk$' glibcxx_assert_fail; do" in engine_stage()[-1]
    assert "exit 1" in engine_stage()[-1]


def test_the_licences_come_along_and_the_design_names_the_version_that_is_built() -> None:
    # Of the engine, and of the code of others in it, wherever that comes to lie in a later version. Some of it has no
    # licence file, only a notice inside the source: those are taken from the files the compiler has really read.
    assert "find LICENSE licenses vendor -type f -iname 'license*'" in " ".join(engine_stage())
    assert "ninja -C /build -t deps" in " ".join(engine_stage())
    assert "[ -s /engine/licenses/NOTICES ]" in " ".join(engine_stage()), "a build that finds none has to stop"
    assert f"llama.cpp {recipe_values()['LLAMA_VERSION']}" in DESIGN.read_text(encoding="utf-8")


def test_the_build_takes_the_engine_from_where_the_recipe_leaves_it() -> None:
    handed_over = re.search(r"^COPY --from=engine /engine (\S+)$", DOCKERFILE.read_text(encoding="utf-8"), re.MULTILINE)
    taken = re.search(r"^LLAMA=(\S+)", BUILD_SCRIPT.read_text(encoding="utf-8"), re.MULTILINE)
    assert handed_over is not None and taken is not None
    assert handed_over[1] == taken[1]


# ---------------------------------------------------------------------------------------------- the service
def unit() -> Unit:
    return parse_unit(UNIT.name, UNIT.read_text(encoding="utf-8"))


def command() -> list[str]:
    return shlex.split(unit().scalar("ExecStart") or "")


def options() -> dict[str, str]:
    """Every option of the command line with its value ("" when it has none)."""
    found: dict[str, str] = {}
    for word in command()[1:]:
        if word.startswith("--"):
            found[word] = ""
        else:
            found[list(found)[-1]] = word
    return found


def test_the_command_line_has_exactly_the_options_that_were_decided() -> None:
    # The engine has some 200 options, and a few of them let it run commands, read files or load from the internet. So a
    # new one is not just added: it is looked up, gets its reason in the unit, and is written down here.
    assert options() == {
        "--host": "/run/pai-llm/engine.sock",
        "--models-dir": "/var/lib/pai-models",
        "--models-max": "1",
        "--no-models-autoload": "",
        "--models-memory-margin": "1",
        "--load-mode": "none",
        "--ctx-size": "8192",
        "--parallel": "1",
        "--ctx-checkpoints": "2",
        "--batch-size": "128",
        "--ubatch-size": "128",
        "--cache-ram": "0",
        "--offline": "",
        "--no-ui": "",
        "--log-verbosity": "1",
    }


def test_no_option_comes_from_anywhere_else() -> None:
    # Every option can also be set by a variable (LLAMA_ARG_...), where the test above would not see it.
    for directive in ("Environment", "EnvironmentFile", "PassEnvironment", "ExecStartPre", "ExecStartPost"):
        assert unit().words(directive) is None, directive


def test_the_connection_lies_in_a_folder_that_only_the_engines_group_may_enter() -> None:
    engine = unit()
    assert PurePosixPath(options()["--host"]).parent == PurePosixPath("/run", engine.scalar("RuntimeDirectory") or "")
    assert options()["--host"].endswith(".sock"), "the engine takes anything else for the name of a network address"
    assert engine.scalar("RuntimeDirectoryMode") == "0750"
    assert engine.scalar("UMask") == "0007", "the group must be able to connect, others must not"


def test_an_old_connection_file_cannot_keep_the_engine_from_starting_again() -> None:
    # The engine leaves the file behind when it ends, and does not start while there is one.
    assert unit().scalar("RuntimeDirectoryPreserve") in {None, "no"}
    assert unit().scalar("Restart") == "on-failure"


def test_there_is_no_way_out_of_the_network_it_lives_in() -> None:
    engine = unit()
    assert engine.scalar("PrivateNetwork") == "yes"
    assert engine.words("IPAddressDeny") == ["any"]
    assert engine.words("IPAddressAllow") == ["localhost"], "the engine and the process of a loaded model talk there"
    assert set(engine.words("RestrictAddressFamilies") or []) == {"AF_UNIX", "AF_INET"}


def test_it_can_start_nothing_but_itself_and_nothing_that_it_brought_along() -> None:
    engine = unit()
    own, *libraries = map(PurePosixPath, engine.words("ExecPaths") or [])
    assert own == PurePosixPath(command()[0]).parent
    # Loading a library counts as executing it. Their folder has programs in it, so each is named by itself.
    assert {library.parent for library in libraries} == {PurePosixPath("/usr/lib/x86_64-linux-gnu")}
    assert {library.name for library in libraries} == {
        "ld-linux-x86-64.so.2",
        "libc.so.6",
        "libgcc_s.so.1",
        "libm.so.6",
        "libstdc++.so.6",
    }
    # "/" leaves out every place that gets a mount of its own, so each of those has to be marked as well.
    of_their_own = {"/tmp", "/var/tmp", *(engine.words("BindPaths") or []), *(engine.words("BindReadOnlyPaths") or [])}  # noqa: S108
    assert set(engine.words("NoExecPaths") or []) == {"/", *of_their_own}
    assert all("noexec" in options for options in empty_folders().values())


def empty_folders() -> dict[str, list[str]]:
    """The folders that are replaced by an empty one, with the options of its mount."""
    entries = (entry.partition(":") for entry in unit().words("TemporaryFileSystem") or [])
    return {path: options.split(",") for path, _, options in entries}


def test_run_and_var_are_empty_for_it_but_for_its_connection_and_the_models() -> None:
    engine = unit()
    assert set(empty_folders()) == {"/run", "/var"}
    assert all("ro" in options for options in empty_folders().values())
    assert engine.words("BindPaths") == [f"/run/{engine.scalar('RuntimeDirectory')}"]
    assert engine.words("BindReadOnlyPaths") == [options()["--models-dir"]]
    # systemd takes one rule for each path. A folder that is also named in one of these is no longer replaced, and the
    # engine sees the real one.
    for directive in ("NoExecPaths", "ExecPaths", "InaccessiblePaths", "ReadOnlyPaths", "ReadWritePaths"):
        named = {path.lstrip("-") for path in engine.words(directive) or []}
        assert not named & set(empty_folders()), directive


def test_the_engine_can_read_the_models_and_change_nothing() -> None:
    (rule,) = [
        line.split() for line in MODELS_FOLDER.read_text(encoding="utf-8").splitlines() if line and line[0] != "#"
    ]
    kind, path, mode, owner, group = rule[:5]
    assert (kind, path) == ("d", options()["--models-dir"])
    # Who owns it instead: tests/security/test_model_store.py. The 2 gives every new file the group of the folder.
    assert (mode, group) == ("2750", unit().scalar("Group")) and owner != unit().scalar("User")
    for directive in ("ReadWritePaths", "StateDirectory", "CacheDirectory", "LogsDirectory"):
        assert unit().words(directive) is None, f"{directive} would give the engine something to write to"
    assert unit().scalar("PrivateTmp") == "disconnected", "temporary files in memory: they end with the service"


def test_it_cannot_even_read_the_code_of_the_other_services_attached_discs_or_shared_memory() -> None:
    backend = parse_unit(BACKEND_UNIT.name, BACKEND_UNIT.read_text(encoding="utf-8"))
    shared, discs = {"/dev/shm", "/dev/mqueue", "/dev/hugepages"}, {"/media", "/mnt", "/srv"}  # noqa: S108
    hidden = {path.lstrip("-") for path in unit().words("InaccessiblePaths") or []}
    assert hidden == {backend.scalar("WorkingDirectory"), *shared, *discs}


def test_it_runs_under_an_account_that_nothing_else_uses() -> None:
    engine = unit()
    assert engine.scalar("User") == engine.scalar("Group") == "pai-llm"
    assert engine.words("SupplementaryGroups") is None, "a further group would open what belongs to that group"


def test_what_no_path_can_lock_is_locked_by_what_it_may_ask_the_kernel() -> None:
    engine = unit()
    # The last line that begins with "~" takes away what the group of ordinary calls allows.
    *_, taken = [line for line in engine.assignments["SystemCallFilter"] if line.startswith("~")]
    given_up = set(taken.removeprefix("~").split())
    assert "memfd_create" in given_up, "a program can be started from a file that exists only in memory"
    assert "@keyring" in given_up, "a key ring outlives the service"
    assert {"io_uring_setup", "io_uring_enter", "io_uring_register", "userfaultfd"} <= given_up
    assert engine.scalar("PrivateIPC") == "yes", "shared memory without a path, which InaccessiblePaths= cannot hide"
    assert engine.scalar("LimitFSIZE") == "0", "it writes no file, and must not fill the folder of its connection"


def test_the_log_keeps_why_a_model_failed_and_never_what_somebody_asked() -> None:
    pattern = unit().scalar("LogFilterPatterns") or ""
    assert pattern.startswith("^"), "a list of what is kept; with a leading ~ it would be a list of what is dropped"
    kept = [
        "0.00.013.099 E llama_model_load: error loading model: tensor 'x' data is not within the file bounds",
        "[42555] 0.00.017.440 E common_fit_params: encountered an error while trying to fit params",
        "[42555] 0.00.018.833 E srv  server_run_i: exiting due to model loading error",
        "[    0] 0.00.011.053 E gguf_init_from_file: failed to read key-value pairs",
    ]
    dropped = [
        "0.12.345.678 W srv    operator(): got exception: ... last read: '\"what somebody asked",
        "0.12.345.678 E srv    operator(): got exception: what somebody asked",
        "[42555] 0.12.345.678 E slot process_token: id 0 | got exception: what the model answered",
        "what somebody asked, in the second line of a message E llama_model_load: ",
    ]
    assert [line for line in kept if not re.search(pattern, line)] == []
    assert [line for line in dropped if re.search(pattern, line)] == []


def test_a_model_that_is_too_large_costs_itself_and_not_the_machine() -> None:
    engine = unit()
    limit = re.fullmatch(r"(\d+)%", engine.scalar("MemoryMax") or "")
    assert limit is not None
    # In GiB: the smallest computer we recommend, and what the system with its window was measured to need on the image.
    smallest, needed = 8, 0.5
    assert (100 - int(limit[1])) / 100 * smallest >= 2 * needed, (
        "whatever a model does, the rest has twice what it needs"
    )
    assert engine.scalar("MemorySwapMax") == "0"
    assert int(engine.scalar("OOMScoreAdjust") or 0) > 0, "the first to be ended when memory runs out"
    assert engine.scalar("OOMPolicy") == "continue", "ending the model's process must not end the service"


# ---------------------------------------------------------------------------------------------- the hook
def test_the_hook_starts_the_engine_inside_the_image_before_it_enables_the_services() -> None:
    text = HOOK.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/sh\n")
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    enabled = f"systemctl enable {UNIT.name} pai-models.socket pai-download.socket"
    assert lines == ["set -e", f"{command()[0]} --version", enabled]
    assert re.search(r"^WantedBy=multi-user\.target$", UNIT.read_text(encoding="utf-8"), re.MULTILINE)
