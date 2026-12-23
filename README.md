# govcon-mcp-server

Standalone, MIT-licensed Model Context Protocol (MCP) server for querying SAM.gov contract opportunities, USASpending federal awards, EU TED procurement tenders, and the US Federal Register over `stdio`. No API keys are required.

## Tools

| Tool | Parameters | Defaults | Official Source |
| --- | --- | --- | --- |
| `search_sam_gov_contracts` | `query`, `naics`, `notice_type`, `set_aside`, `limit` | `""`, `""`, `""`, `""`, `10` | SAM.gov search API (`/api/prod/sgs/v1/search/`) + opportunity detail API |
| `search_usaspending_awards` | `query`, `naics`, `award_type`, `limit` | `""`, `""`, `"contracts"`, `10` | USASpending API v2 (`/api/v2/search/spending_by_award/`) |
| `search_eu_ted_tenders` | `query`, `country`, `cpv`, `limit` | `""`, `""`, `""`, `10` | EU TED API v3 (`/v3/notices/search`) |
| `search_federal_register` | `query`, `document_type`, `agency`, `days_back`, `limit` | `""`, `""`, `""`, `60`, `10` | Federal Register API v1 (`/api/v1/documents.json`) |

All four tools are read-only, return compact JSON, and clamp `limit` to `1..50` (default `10`).

- `search_sam_gov_contracts` returns active opportunities sorted by most recently modified and concurrently fetches each opportunity's detail record for primary contracting officer name, email, and phone, plus NAICS codes and set-aside values. `notice_type` accepts SAM.gov codes (`o`, `k`, `p`, `r`, `s`, `a`, `g`, `i`, `u`), and `naics` accepts one or more comma-separated 2 to 6 digit codes.
- `search_usaspending_awards` queries awards over the trailing 365 days sorted by award amount descending. `award_type` accepts `contracts`, `grants`, or `idvs`.
- `search_eu_ted_tenders` queries active notices from the trailing 60 days ordered by `publication-date DESC`. `country` accepts comma-separated ISO-3 codes (such as `NOR`, `DEU`, `FRA`) and `cpv` accepts comma-separated 8-digit CPV codes.
- `search_federal_register` returns newest matching documents within `days_back` (`1..3650`). `document_type` accepts `PRESDOCU`, `RULE`, `PRORULE`, or `NOTICE`, and `agency` accepts Federal Register slugs or common acronyms (such as `dod`, `epa`, `sec`, `fda`).

## Local `stdio` vs Hosted Scheduled Alerts & Bulk Export

Use this free MIT server for interactive GovCon/RegTech searches (`<=50` records per call) in Claude or Cursor. When you need daily cron schedules, persistent `onlyNew` deduplication (so you only see newly posted RFPs, awards, tenders, or Executive Orders), bulk CSV/JSON exports, or Slack/HubSpot/n8n pipelines:

| Option | Pricing | What You Get |
| --- | --- | --- |
| **Zero-Install Remote MCP & x402 (Base USDC)** | `$0` MCP preview · `$0.005–$0.01/call` Base USDC (`eip155:8453`, zero API key) | Streamable HTTP MCP at [vimplement-tools.pages.dev/api/mcp](https://vimplement-tools.pages.dev/api/mcp) · Pay-per-call bulk JSON: [`/api/x402/sam`](https://vimplement-tools.pages.dev/api/x402/sam) (`$0.01`), [`/api/x402/ted`](https://vimplement-tools.pages.dev/api/x402/ted) (`$0.01`), [`/api/x402/brreg`](https://vimplement-tools.pages.dev/api/x402/brreg) (`$0.005`) · [x402 Docs](https://vimplement-tools.pages.dev/x402/) · [`/.well-known/x402`](https://vimplement-tools.pages.dev/.well-known/x402) |
| **Hosted Apify PPE Actors** | `$2.50–$3 / 1,000` (Gold `-40%` · `$0.00005` start · `$5/mo` free credit) | [SAM.gov Contracts (`$3/1k`, Gold `$1.80`)](https://apify.com/vimplement/sam-gov-federal-contracts-api) · [USASpending Awards (`$3/1k`, Gold `$1.80`)](https://apify.com/vimplement/usaspending-federal-contract-awards-api) · [EU & Norway TED Tenders (`$3/1k`, Gold `$1.80`)](https://apify.com/vimplement/eu-ted-public-procurement-tenders-api) · [US Federal Register Rules & EOs (`$2.50/1k`, Gold `$1.50`)](https://apify.com/vimplement/federal-register-rules-executive-orders-api) ([45s Demo](https://youtu.be/NbVoSzd7xgM)) |
| **Ready-to-Import n8n Workflows** | Free (MIT JSON) | [Workflows #09 (SAM.gov), #13 (EU TED), #14 (USASpending) & #17 (Federal Register)](https://vimplement-tools.pages.dev/n8n-templates/) |
| **Done-For-You 48h Async Setup** | `$299` flat (`$0` retainer) | [Daily NAICS/CPV tender & rule alerts wired into Slack, HubSpot, Clay, Sheets, or n8n in 48h](https://vimplement-tools.pages.dev/dfy-setup/?preset=govcon) |

### Zero-Install Remote MCP & x402 Base USDC Pay-Per-Call

Skip local `uvx`/Python installs by connecting directly to the hosted Streamable HTTP MCP server (zero API key required):

```bash
claude mcp add --transport http vimplement-live https://vimplement-tools.pages.dev/api/mcp
```

Cursor / Claude Desktop `mcp.json`: `{"mcpServers": {"vimplement-live": {"url": "https://vimplement-tools.pages.dev/api/mcp"}}}`

For direct pay-per-call bulk JSON on Base Mainnet USDC (`eip155:8453`, zero accounts or API keys): [`/api/x402/sam`](https://vimplement-tools.pages.dev/api/x402/sam) (`$0.01`, up to 20 solicitations), [`/api/x402/ted`](https://vimplement-tools.pages.dev/api/x402/ted) (`$0.01`, up to 50 tenders), and [`/api/x402/brreg`](https://vimplement-tools.pages.dev/api/x402/brreg) (`$0.005`, up to 20 Norwegian companies) — see [x402 Docs](https://vimplement-tools.pages.dev/x402/) and [`/.well-known/x402`](https://vimplement-tools.pages.dev/.well-known/x402).

## Installation

Run directly with `uvx`:

```bash
uvx --from git+https://github.com/bergvictor/govcon-mcp-server govcon-mcp
```

Or install with `pip` inside a virtual environment (Python 3.10+):

```bash
python -m venv .venv
.venv/bin/pip install git+https://github.com/bergvictor/govcon-mcp-server.git
```

Or run with Docker:

```bash
docker run -i --rm ghcr.io/bergvictor/govcon-mcp-server:0.1.0
```

## Client Configuration

### Claude Desktop

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "govcon-mcp": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/bergvictor/govcon-mcp-server", "govcon-mcp"]
    }
  }
}
```

### Cursor

Add the same `mcpServers` entry to `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global):

```json
{
  "mcpServers": {
    "govcon-mcp": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/bergvictor/govcon-mcp-server", "govcon-mcp"]
    }
  }
}
```

### Claude Code

```bash
claude mcp add govcon-mcp -- uvx --from git+https://github.com/bergvictor/govcon-mcp-server govcon-mcp
```

## Example Prompts

- `Find active SAM.gov solicitations (notice_type o) for cybersecurity under NAICS 541512 with contracting officer contact details.`
- `Show the largest USASpending federal contract awards for NAICS 541511 over the past year.`
- `List recent active EU TED tenders in NOR under CPV 72000000.`
- `Fetch Federal Register final rules (RULE) from EPA published in the last 30 days.`

## Development

```bash
git clone https://github.com/bergvictor/govcon-mcp-server.git
cd govcon-mcp-server
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -v
```

## License

[MIT](LICENSE)

## Related Tools & Guides

- Hosted Apify Actors (`onlyNew` dedup, schedules, CSV/JSON & Slack/n8n; up to 40% off on Apify Gold, `$0.00005` start): [SAM.gov Contracts (`$3/1k`)](https://apify.com/vimplement/sam-gov-federal-contracts-api) · [USASpending Awards (`$3/1k`)](https://apify.com/vimplement/usaspending-federal-contract-awards-api) · [EU & Norway TED Tenders (`$3/1k`)](https://apify.com/vimplement/eu-ted-public-procurement-tenders-api) · [US Federal Register (`$2.50/1k`, Gold `$1.50/1k`)](https://apify.com/vimplement/federal-register-rules-executive-orders-api) · [45s Federal Register Demo (#19)](https://youtu.be/NbVoSzd7xgM) · [GovCon & Tenders Suite](https://vimplement-tools.pages.dev/govcon-tenders-api/)
- Guide — Automate US Federal Register Final Rules, Proposed Rules & Executive Orders alerts in Python & n8n (2026): [vimplement-tools.pages.dev/guides/federal-register-rules-executive-orders-python-n8n](https://vimplement-tools.pages.dev/guides/federal-register-rules-executive-orders-python-n8n/)
- Guide — US Federal Register API Python tutorial (Executive Orders, EO 12866 rules & n8n alerts): [vimplement-tools.pages.dev/guides/federal-register-api-python-executive-orders-alerts](https://vimplement-tools.pages.dev/guides/federal-register-api-python-executive-orders-alerts/)
- Guide — SAM.gov API Python tutorial (zero-key federal contract search): [vimplement-tools.pages.dev/guides/sam-gov-api-python-tutorial](https://vimplement-tools.pages.dev/guides/sam-gov-api-python-tutorial/)
- Guide — SAM.gov & EU TED tender alerts into Slack or HubSpot via n8n: [vimplement-tools.pages.dev/guides/sam-gov-eu-ted-tenders-n8n-alerts](https://vimplement-tools.pages.dev/guides/sam-gov-eu-ted-tenders-n8n-alerts/)
- Done-for-you 48h async pipeline setup ($299 flat): [vimplement-tools.pages.dev/dfy-setup/?preset=govcon](https://vimplement-tools.pages.dev/dfy-setup/?preset=govcon)
- Full 22-tool hosted MCP toolkit: [github.com/bergvictor/vimplement-mcp-toolkit](https://github.com/bergvictor/vimplement-mcp-toolkit)
