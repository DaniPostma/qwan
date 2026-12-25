# QWAN

QWAN is an experimental **neural retrieval engine**.

The idea was simple: compile a dataset into a single `.qbin` file, then use a small C++ runtime to retrieve and reason over it — no huge model weights and no server. Kinda like a cross between a search engine and a tiny neural model.

## Status

This project is **paused and unfinished**.

- The dataset compiler and the C++ runtime are here.
- The **neural part is still mostly missing**.
- I kinda gave up on it because I ran out of budget.

I might make a few more commits later, but I'm not sure yet.

## Contributing

Feel free to open PRs — I'll merge them.

If this gets over **100 stars**, I'll think about continuing it and putting more budget into it.

## Build

```sh
make -j
./build/qwan-compile --help
```

Datasets, model weights, and compiled `.qbin` files are not included in the repo.
