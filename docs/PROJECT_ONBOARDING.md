# Optional project onboarding

Use `project-onboarding` when a person wants to understand a project or operating
procedure. It creates a short source-backed explanation and one bounded practice
exercise. It does not turn ordinary coding tasks into lessons, grade a person's
ability, create a learner profile or automatically promote claims into memory.

The [skill](../skills/project-onboarding/SKILL.md) loads only when selected. The
coordinator recipe fixes `workspace`, `read`, `Read`/`Glob`/`Grep`, 240 seconds
and twelve turns. Explicit overrides may narrow these limits, never widen them.
It works with both native Claude and FCC pools without adding tools or packages.

## Bounded unattended lesson

Discover with `harness_capabilities`:

```json
{"topic":"recipes","query":"project-onboarding"}
```

Submit with `harness_submit`, replacing the path and source files with real
authorized inputs. The lesson is returned for a person to read; this unattended
task does not wait for answers:

```json
{
  "idempotency_key":"onboarding-context-v1",
  "recipe":"project-onboarding",
  "workdir":"/absolute/path/to/claude-harness",
  "acceptance_criteria":"Explain skill selection versus tool permission using cited source locations; include one exercise with its solution separated; identify missing evidence; make no file changes or claims about the learner's understanding.",
  "task":"Explain the difference between selecting a skill and granting a tool. I know Python but am new to this harness. Read the relevant parts of docs/SKILLS.md, lib/skills.py and lib/task_recipes.py. Give a three-step explanation with source locations, then one exercise predicting whether a read-only recipe can add Bash. Put the answer and source evidence after a clearly marked solution heading. Do not run commands, change files or claim that I completed the exercise."
}
```

The parent checks each material claim against the cited source. The presence of
an answer key or the agent's successful report does not prove the learner
understood anything. A later response is evidence only for that response.

## Direct CLI and interactive use

Recipes are a coordinator feature. Direct CLI use selects equivalent tools and
the skill explicitly. Replace the paths with a checked-out project and a task
file containing the goal, background and selected inputs:

```bash
python3 bin/harness run --backend claude-native --auth subscription \
  --model sonnet --profile workspace --workdir /absolute/path/to/project \
  --only-tools Read,Glob,Grep --skill project-onboarding \
  --timeout 240 --max-turns 12 --task-file /absolute/path/to/lesson.txt
```

Add `--dry-run` to inspect preparation without launching a model. An existing
native installation needs its normal Claude authentication and Python runtime
(3.13+ on macOS, 3.11+ on Linux). See [native setup](NATIVE_CLAUDE.md).
For FCC, omit the native-only `--auth` option and select an explicitly reviewed
model from [the local model catalog](MODELS.md). For example, after checking
that `north` is currently eligible:

```bash
python3 bin/harness run --backend fcc \
  --model north --profile workspace --workdir /absolute/path/to/project \
  --only-tools Read,Glob,Grep --skill project-onboarding \
  --timeout 240 --max-turns 12 --task-file /absolute/path/to/lesson.txt
```

This skill does not add a free provider or establish a model's availability.

For a person answering in the terminal:

```bash
python3 bin/harness interactive --backend claude-native --auth subscription \
  --model sonnet --profile workspace --workdir /absolute/path/to/project \
  --only-tools Read,Glob,Grep --skill project-onboarding --timeout 900
```

Ask for the specific lesson after launch. The skill requests at most one useful
diagnostic question at a time, explains a concrete mechanism and offers a short
exercise. Interactive mode has its existing timeout and reporting semantics;
it is not the unattended twelve-turn recipe. Neither invocation grants Bash,
file writes, installation, deployment or access to unrelated personal records.

## Practice and acceptance

Choose exercises with an observable answer: trace a code path, identify which
source field controls a timeout, or predict a supplied fixture's output. Keep
hints and solutions separate. Execute proposed commands only in a separately
authorized practical task after reviewing their targets and effects.

If an explanation is wrong, fix that explanation from the source before adding
more dependent material. If a file or prerequisite is missing, report the
specific gap. Do not substitute a guessed implementation or infer ignorance
from the absence of a learning record.

No LearnHarness data is imported. No upstream code or prompt text is bundled.
The original workflow takes inspiration from its separate diagnostic and
teaching stages; see [adoption boundaries](LEARNHARNESS_ADOPTION.md).
