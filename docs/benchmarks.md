# Benchmarks

Counting accuracy and runtime of the analysis pipeline. Rerun after every
analysis change (`uv run python scripts/benchmark.py`, and `--folder` for
real plates) and add the table here with the date and machine.

Target (build plan 4.8): within ±5 % for 30 to 300 colonies, < 3 s per plate
on the lab PC.

## 2026-12-20: baseline, synthetic only (cloud dev container, 4 cores)

Synthetic backlight spread plates, 10 % of colonies in touching pairs and
triplets. The generator draws idealised domed colonies, so these numbers are a
regression baseline, not a claim about real plates. Real-plate numbers come
with build plan 4.9.

### Synthetic suite

Algorithm `classical-1.0`, parameters `5ec01a72122d18d9`.

| plate | true | counted | error | error % | flags | runtime (s) |
|---|---:|---:|---:|---:|---|---:|
| small-10 | 10 | 10 | +0 | +0.0 |  | 0.72 |
| small-30 | 30 | 30 | +0 | +0.0 |  | 0.73 |
| small-100 | 100 | 100 | +0 | +0.0 |  | 0.77 |
| small-300 | 300 | 300 | +0 | +0.0 |  | 0.90 |
| small-1000 | 1000 | 998 | -2 | -0.2 |  | 1.43 |
| medium-10 | 10 | 10 | +0 | +0.0 |  | 0.70 |
| medium-30 | 30 | 30 | +0 | +0.0 |  | 0.73 |
| medium-100 | 100 | 100 | +0 | +0.0 |  | 0.72 |
| medium-300 | 300 | 300 | +0 | +0.0 |  | 0.90 |
| medium-1000 | 1000 | 1001 | +1 | +0.1 | tntc | 1.50 |
| large-10 | 10 | 10 | +0 | +0.0 |  | 0.70 |
| large-30 | 30 | 30 | +0 | +0.0 |  | 0.75 |
| large-100 | 100 | 100 | +0 | +0.0 |  | 0.81 |
| large-300 | 300 | 299 | -1 | -0.3 |  | 1.12 |

Worst error for 30 to 300 colonies: 0.3 %.
Median runtime: 0.76 s per plate.


## 2026-12-21: darkfield and top light, synthetic only (cloud dev container, 4 cores)

Build plan 7.4. Same generator and suite as above, drawn in darkfield and
top-light mode (`--mode DF`, `--mode TOP`). Real-plate numbers per mode come
with the 20-plate HIL benchmark.

### Synthetic suite, DF

Algorithm `classical-1.0`, parameters `5ec01a72122d18d9`.

| plate | true | counted | error | error % | flags | runtime (s) |
|---|---:|---:|---:|---:|---|---:|
| small-10 | 10 | 10 | +0 | +0.0 |  | 0.65 |
| small-30 | 30 | 30 | +0 | +0.0 |  | 0.69 |
| small-100 | 100 | 100 | +0 | +0.0 |  | 0.73 |
| small-300 | 300 | 300 | +0 | +0.0 |  | 0.82 |
| small-1000 | 1000 | 1001 | +1 | +0.1 | tntc | 1.38 |
| medium-10 | 10 | 10 | +0 | +0.0 |  | 0.63 |
| medium-30 | 30 | 30 | +0 | +0.0 |  | 0.63 |
| medium-100 | 100 | 100 | +0 | +0.0 |  | 0.62 |
| medium-300 | 300 | 300 | +0 | +0.0 |  | 0.81 |
| medium-1000 | 1000 | 1001 | +1 | +0.1 | tntc | 1.30 |
| large-10 | 10 | 10 | +0 | +0.0 |  | 0.59 |
| large-30 | 30 | 30 | +0 | +0.0 |  | 0.62 |
| large-100 | 100 | 100 | +0 | +0.0 |  | 0.80 |
| large-300 | 300 | 300 | +0 | +0.0 |  | 1.01 |

Worst error for 30 to 300 colonies: 0.0 %.
Median runtime: 0.71 s per plate.


### Synthetic suite, TOP

Algorithm `classical-1.0`, parameters `5ec01a72122d18d9`.

| plate | true | counted | error | error % | flags | runtime (s) |
|---|---:|---:|---:|---:|---|---:|
| small-10 | 10 | 10 | +0 | +0.0 |  | 0.62 |
| small-30 | 30 | 30 | +0 | +0.0 |  | 0.65 |
| small-100 | 100 | 100 | +0 | +0.0 |  | 0.66 |
| small-300 | 300 | 301 | +1 | +0.3 |  | 0.81 |
| small-1000 | 1000 | 1001 | +1 | +0.1 | tntc | 1.32 |
| medium-10 | 10 | 10 | +0 | +0.0 |  | 0.64 |
| medium-30 | 30 | 30 | +0 | +0.0 |  | 0.65 |
| medium-100 | 100 | 100 | +0 | +0.0 |  | 0.71 |
| medium-300 | 300 | 300 | +0 | +0.0 |  | 0.86 |
| medium-1000 | 1000 | 1002 | +2 | +0.2 | tntc | 1.31 |
| large-10 | 10 | 10 | +0 | +0.0 |  | 0.63 |
| large-30 | 30 | 30 | +0 | +0.0 |  | 0.68 |
| large-100 | 100 | 100 | +0 | +0.0 |  | 0.81 |
| large-300 | 300 | 300 | +0 | +0.0 |  | 1.04 |

Worst error for 30 to 300 colonies: 0.3 %.
Median runtime: 0.69 s per plate.

