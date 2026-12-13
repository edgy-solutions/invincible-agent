# Measure overlay example (invented)

An invented measure, `fin_example_spend_pace`. No real program, customer or contract is behind it.

- `rows/`: the measure row (YAML), shaped like the `fin_tcpi.yaml` sample, plus `interface: 1`.
- `code/`: the one package (`example_measures/`) and one `<measure_id>.cases.json` per code row.

Run the kit from the repo root (write the report outside this folder):

    uv run --no-sync python -m agent_fleet.finance_agent.measure_kit check \
      --rows examples/measure_overlay/rows --code examples/measure_overlay/code \
      --package example_measures --commit <sha> --out <path>

A real deployment commits the kit's report, `measure-kit-report.json`, beside its code, at the
commit it pins.
