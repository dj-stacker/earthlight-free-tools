# FlowLang 0.1.0

FlowLang is a small programming language that reads like plain English. You write a program as a set of named **flows**. Each flow is a list of **steps**, and each step has an English name such as `step: classify the document` followed by a short block of code.

The step names are part of the language, not comments. The interpreter keeps them and prints them as it runs, so the output reads like a log of what the program set out to do.

FlowLang also has built-in AI-style commands: `summarize`, `classify`, `ask`, `extract`, `translate`, `ner` and `embed`. In this release they are **offline stand-ins**: they show what they would do and return placeholder results. Nothing is sent to any AI service. This lets you design and test a pipeline before connecting anything.

## Who it is for

- Students and hobbyists who want a gentle, readable language to learn from.
- Anyone sketching out an AI workflow who wants the plan to be easy to read and review.
- People curious about how a language works: the whole interpreter (lexer, parser, executor and plugin system) is one readable Python file.

## Requirements

- Windows, macOS or Linux.
- Python 3.10 or later (when running from the script).
- No packages to install. FlowLang uses only the Python standard library.
- No external programs.

## How to run

FlowLang is a command-line program. Open a terminal (Terminal on macOS, Command Prompt or PowerShell on Windows) in the folder with the files.

```
python3 flowlang.py --demo          # run the built-in demo
python3 flowlang.py examples.fl     # run the 14 included examples
python3 flowlang.py my_program.fl   # run your own program
python3 flowlang.py --version       # show the version
```

On Windows, type `python` or `py` instead of `python3` if that is how Python is set up. Running with no arguments also runs the demo.

If you downloaded a packaged version, run it from a terminal the same way, using the program name in place of `python3 flowlang.py`.

FlowLang files are plain text and use the `.fl` ending by convention.

## A short tour of the language

### Program layout

A program has three kinds of top-level blocks: `config` for settings, `define` for reusable functions, and `flow` for pipelines. Blocks are marked by indentation, as in Python. Use 4 spaces per level. Lines starting with `#` are comments.

```
config:
    ai_model = "example-model"
    temperature = 0.2

flow hello_world:
    step: print greeting
    do:
        emit("Hello, FlowLang!")
```

`emit(...)` prints a value as the program's output.

### Values and variables

```
name   = "Alice"            # text
count  = 42                 # whole number
ratio  = 0.87               # decimal number
active = true               # true or false
items  = ["a", "b", "c"]    # list
rec    = {"key": "value"}   # dictionary
total  = 10 + 5 * 2         # arithmetic: + - * /
msg    = "Hi, " + name      # + joins text
first  = items[0]           # list index
```

Use quoted keys in dictionaries, as shown. A bare word as a key is treated as a variable name.

### Functions

```
define add(a, b):
    return a + b

flow use_functions:
    step: add two numbers
    do:
        total = add(40, 2)
        emit(total)
```

### Choices and loops

```
flow grading:
    step: grade each score
    do:
        loop score in [95, 82, 61]:
            if score >= 90:
                emit("A")
            else:
                emit("B or lower")
```

Comparisons are `==`, `!=`, `>`, `<`, `>=` and `<=`. `range(n)` gives the numbers 0 to n-1 for counting loops.

### Checks and recovery

`assert` stops the program with a message if a condition is false. A step can have a `fallback:` block that runs if anything in the step fails. `expect:` notes the kind of result a step should produce (it is recorded but not yet enforced).

```
flow safe_summary:
    step: condense long text
    expect: str
    do:
        text = "A long piece of text to condense..."
        assert len(text) > 0, "Nothing to summarize"
        emit(summarize(text, max_words=20))
    fallback:
        emit("Summary unavailable")
```

### Parallel steps

A `parallel:` block groups steps that could run at the same time. In this release they run one after another.

### AI commands

```
label = classify(text, options=["legal", "financial", "hr"])
brief = summarize(text, max_words=20)
facts = extract(text, fields=["date", "amount"])
words = translate("Thank you", target="es")
reply = ask("Suggest a title for this article")
```

There is also a `confidence` value you can test, for example `if confidence >= 0.85:`. In this release it is always 1.0.

### Other built-in commands

`print`, `len`, `int`, `float`, `str`, `sort` (with optional `by=` and `limit=`), `range`, `swap`, `intersect`, `has_columns`, `read`, `write`, `read_lines`, `read_json`, `read_csv`, `list_files` and `http_get`. Lists also accept methods such as `items.append(x)`.

Note: `sort(numbers)` sorts from smallest to largest. `sort(records, by="score")` sorts a list of dictionaries from largest to smallest by that field.

## Connecting a real AI service

Each AI command is a small Python class in `flowlang.py` (for example `AISummarizePlugin`) with one `execute()` method. To connect a real service, replace that method's body with a call to the service of your choice. Your `.fl` programs do not need to change. Keep any API key in an environment variable, never in the script.

## Privacy

Nothing leaves your computer unless your own program asks for it. The AI commands are offline stand-ins. The only command that uses the network is `http_get`, and only when a program calls it. The `read`, `write` and related commands touch only the files your program names.

## Licence and third-party software

Free software, MIT licence, from EarthLight (earthlight.ca). Check your download is EarthLight's exact file at earthlight.ca/verify/

FlowLang uses only the Python standard library (Python Software Foundation License). Packaged versions include the Python runtime under that licence.
