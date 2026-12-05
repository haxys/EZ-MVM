# Examples

| Path | What it is |
|---|---|
| [`projects/choreography.toml`](projects/choreography.toml) | A project choreographed before any footage exists: sections with their own tempo, pacing and layouts, hand-placed shots with placeholders, a speed ramp, a pulse effect, intro, watermark and credits |
| [`plugins/ezmvm-example-plugin/`](plugins/ezmvm-example-plugin/README.md) | A template plugin package with a transition (`blinds`), an overlay (`cinema_bars`) and a shot effect (`vignette_flash`) |

Preview the example project (it needs only a `song.mp3` next to it; every slot without a clip renders as a
labelled color field):

```sh
./ezmvm.sh animatic docs/examples/projects/choreography.toml
```

Install the example plugin into EZ-MVM's environment, from the EZ-MVM folder:

```sh
uv pip install -e docs/examples/plugins/ezmvm-example-plugin
./ezmvm.sh plugins
```

See [Choreography](../user/choreography.md) and [Writing plugins](../developer/plugins.md).
