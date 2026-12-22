# Declared script inputs and the static linking heuristic

Every shipped rule shell invokes only literal `scripts/...` paths that are
declared as rule inputs: rules that call `export_config.py` declare
`main.oxoflow` and `scripts/export_config.py`; the other script rules declare
their own scripts (`scripts/annotate_genes.py`, `scripts/ucsc_hub.py`).
External `--workdir` targeted runs can therefore link helpers even inside
`$()`. This is verified by `validate`/`lint`, the static
tests, and the real-engine external `--workdir` tests.

`test/test_script_linking.py` is a **defensive static heuristic**, not a
complete POSIX shell parser or security boundary. It checks only explicitly
tested classes:

- positional script arguments for listed interpreters (Python `-c`/`-m`;
  shell `-c`/`-s` and clustered flags; Perl `-e`/`-E`/option args; Ruby `-e`
  and attached `-K`/`-F`; Node `-e`/`-p`/`--eval`/`--print`; PHP `-r` vs
  `-f`/`--file`; Rscript `-e`/`--expr` vs `--file`; awk/gawk
  `-f`/`--file`/`-i`/`--include`; Lua/Julia `-e`);
- listed wrapper prefixes (`env`/`env -S`, `timeout`, `sudo`, `nice`, `nohup`,
  `stdbuf`, `ionice`, `command`, `exec`, `/usr/bin/time` with tested
  `-o`/`-f`, `--output`/`--format`, `builtin`, `xargs`);
- tested stdin cases (heredoc, here-string, `<`, pipeline), direct executable
  script paths, recursive tested shell `-c`/`eval` code, transitive script
  chains, and fully literal tracked `SDIR=scripts` concatenations.

Forms outside this matrix (functions/aliases, dynamically constructed
commands, indirect execution through unlisted programs, untested option or
expansion forms) may be missed: declare script inputs explicitly rather than
relying on the heuristic.
