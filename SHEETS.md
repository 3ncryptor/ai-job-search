# Google Sheets

Notion is the main store ([NOTION_STORE.md](NOTION_STORE.md)). When you'd
rather sort, filter or share a spreadsheet, this copies your leads,
applications and outreach to one. It is one way: nothing in the sheet comes
back.

## A CSV for File > Import

```bash
python3 tools/sheets_sync.py export        # reports/sheets/leads.csv, applications.csv, outreach.csv
```

`reports/` is gitignored. In Google Sheets, **File > Import** takes each file.

## Straight into a sheet you own

```bash
export GOOGLE_SHEETS_TOKEN="$(gcloud auth print-access-token --scopes=https://www.googleapis.com/auth/spreadsheets)"
python3 tools/sheets_sync.py push --sheet <spreadsheet id>
```

Make three tabs named **Leads**, **Applications** and **Outreach** once. Each
push replaces what they hold. The token lasts about an hour, is read from the
environment only and is never written to a file.

## What is copied

| Tab | Columns |
|---|---|
| Leads | Title, company, link, location, pay (as listed and in your filter's currency), filter verdict, remote label, fit and rank scores, company quality, your decision, dates |
| Applications | Date, company, role, role type, channel, status, fit rating, link, deadline, CV file |
| Outreach | Kind, company, contact's name, role and address, status, dates, follow-ups sent, the job it's about |

Posting text, your persona and email bodies are never copied. A cell that
would start a spreadsheet formula (`=`, `+`, `-`, `@`) is written as text, so
a job title can't run a formula in your sheet.
