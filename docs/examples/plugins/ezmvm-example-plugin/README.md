# ezmvm-example-plugin

A template for third-party EZ-MVM plugins: one transition (`blinds`), one overlay (`cinema_bars`)
and one shot effect (`vignette_flash`).

```sh
uv pip install -e docs/examples/plugins/ezmvm-example-plugin   # from the EZ-MVM folder
./ezmvm.sh plugins                                                # all three now show up
./ezmvm.sh effects vignette_flash                                 # its options, read from `params`
```

Use them in a project file like any built-in:

```toml
[transitions]
pool = ["fade", "blinds"]

[[overlays]]
type = "cinema_bars"
ratio = 2.39

[[sections]]
name = "Chorus"
start = 32.0
effects = [{ type = "vignette_flash", on = "beats", strength = 0.8 }]
```

The effect also gets a checkbox and controls in the app's Effects box, with no GUI code.
See [Writing plugins](../../../developer/plugins.md) for the steps.
