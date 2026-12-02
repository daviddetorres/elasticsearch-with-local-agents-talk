# Elastic CLI (project-local)

The [Elastic CLI](https://www.elastic.co/docs/reference/elastic-cli) (`elastic`, npm `@elastic/cli`) is the official command-line client for Elasticsearch and Kibana. In this repo it backs the DeepSeek Harness **`es_cli`** tool (the only ES|QL path in the harness).

## Setup

```bash
npm install -g @elastic/cli   # Node 22.12+
cp stack.env.example stack.env   # if needed
python3 scripts/setup_elastic_cli_context.py
elastic --config-file config/elastic-cli/elasticrc.yml --use-context local-kibana-lab status
elastic --config-file config/elastic-cli/elasticrc.yml --use-context local-kibana-lab \
  stack es esql query --format txt --query 'FROM bench-case-a | LIMIT 3'
```

`setup_elastic_cli_context.py` writes `config/elastic-cli/elasticrc.yml` (gitignored) with context **`local-kibana-lab`**, reading URLs and `ELASTIC_PASSWORD` from `stack.env`.

Optional env overrides (same as the **`es_cli`** harness plugin): `ELASTIC_CLI_CONFIG_FILE`, `ELASTIC_CLI_CONTEXT`.

## Harness

After `python3 scripts/setup_deepseek_harness.py`, the **`es_cli`** plugin is registered in `DSH_HOME`:

| Tool | Implementation |
|------|----------------|
| `es_cli` | `elastic --config-file … --use-context local-kibana-lab stack es esql query` (or `cat indices`) |
