# ezmvm-example-plugin

A template for third-party EZ-MVM plugins: one transition (`blinds`) and one overlay (`cinema_bars`).

```sh
uv pip install -e examples/ezmvm-example-plugin   # from the EZ-MVM folder
./ezmvm.sh plugins                                 # both now show up
```

Use them in a project file like any built-in:

```toml
[transitions]
pool = ["fade", "blinds"]

[[overlays]]
type = "cinema_bars"
ratio = 2.39
```
