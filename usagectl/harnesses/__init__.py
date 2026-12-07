"""One adapter per harness. Each module exposes NAME, exists(home) and
scan(home, read_from, quality, progress) yielding traces.Call and
traces.PrLink records. Adding a harness = one new module here plus its
entry in traces._adapters()."""
