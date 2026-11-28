# AIS Campaign Studio architecture (v2)

Solution Builder / databricks-architecture format. Loaded into the Solution Builder project at https://solution-builder-7474653032716490.aws.databricksapps.com/project/5d1f32fc-3bad-4cae-ac72-3ab1213e3787?archTab=AIS+Campaign+Studio

```json
[
 {
  "name": "AIS Campaign Studio",
  "aspect": "16:9",
  "story": "AIS's product catalog (Comviva-style Excel of offers x segments) lands in a Unity Catalog volume, Lakeflow turns it into governed gold offers, and Campaign Studio turns each offer x segment into a fact-checked Thai and English campaign: copy, on-brand creatives in every channel size, Brand QA, a reviewed approval in Lakebase, and natural-language analytics through a Genie Agent.",
  "columns": [
   "sources",
   "ingest",
   "data",
   "intel",
   "apps",
   "people"
  ],
  "nodes": [
   {
    "id": "src-catalog",
    "type": "source",
    "col": "sources",
    "row": 1,
    "label": "Product catalog",
    "icon": "csv",
    "desc": "Excel: offers x segments"
   },
   {
    "id": "src-results",
    "type": "source",
    "col": "sources",
    "row": 2,
    "label": "Campaign results",
    "icon": "csv",
    "desc": "Sends, clicks, revenue"
   },
   {
    "id": "lakeflow",
    "type": "lakeflow-block",
    "col": "ingest",
    "row": 1,
    "label": "Lakeflow pipeline",
    "desc": "Auto Loader Excel, expectations, ai_translate, gold offers"
   },
   {
    "id": "lakehouse",
    "type": "sql-lakehouse",
    "col": "data",
    "row": 1,
    "label": "Lakehouse",
    "desc": "Gold offers, plans, creatives, results"
   },
   {
    "id": "volume",
    "type": "uc-volume",
    "col": "data",
    "row": 2,
    "label": "UC Volume",
    "desc": "Excel drops, style kits, scenes, PNGs"
   },
   {
    "id": "genie",
    "type": "genie",
    "col": "intel",
    "row": 1,
    "label": "Genie Agent",
    "desc": "Ask campaigns in plain language"
   },
   {
    "id": "fmapi",
    "type": "ai-gateway",
    "col": "intel",
    "row": 2,
    "label": "Foundation Model APIs",
    "desc": "Copy, judge, vision QA, scenes"
   },
   {
    "id": "mlflow",
    "type": "mlops",
    "col": "intel",
    "row": 3,
    "label": "MLflow Tracing",
    "desc": "One trace per run, in UC"
   },
   {
    "id": "app",
    "type": "databricks-apps-work",
    "col": "apps",
    "row": 1,
    "label": "Campaign Studio app",
    "desc": "Import, compose, review, launch"
   },
   {
    "id": "lakebase",
    "type": "lakebase",
    "col": "apps",
    "row": 2,
    "label": "Lakebase",
    "desc": "Approvals, versions, guardrails"
   },
   {
    "id": "mcp",
    "type": "hosted-mcps",
    "col": "apps",
    "row": 3,
    "label": "MCP server",
    "desc": "Tools for Campaign Agents"
   },
   {
    "id": "jobs",
    "type": "lakeflow-jobs",
    "col": "apps",
    "row": 4,
    "label": "Lakeflow Jobs",
    "desc": "Weekly batch generation"
   },
   {
    "id": "user",
    "type": "logo",
    "col": "people",
    "row": 1,
    "icon": "file:persona/user",
    "text": "AIS CVM / Deloitte"
   },
   {
    "id": "agent",
    "type": "source",
    "col": "people",
    "row": 3,
    "label": "Campaign Agent",
    "icon": "unstructuredData",
    "desc": "CMM / CustomerLake"
   },
   {
    "id": "db-platform",
    "type": "db-platform",
    "pin": {
     "at": "top-left",
     "to": "platform-box"
    }
   },
   {
    "id": "governance-block",
    "type": "governance-block",
    "pin": {
     "at": "top-right",
     "to": "platform-box"
    }
   },
   {
    "id": "platform-box",
    "type": "box",
    "z": -1,
    "wraps": [
     "lakeflow",
     "lakehouse",
     "volume",
     "genie",
     "fmapi",
     "mlflow",
     "app",
     "lakebase",
     "mcp",
     "jobs"
    ]
   }
  ],
  "edges": [
   {
    "id": "e1",
    "from": "src-catalog",
    "to": "lakeflow@in-direct",
    "flow": true
   },
   {
    "id": "e2",
    "from": "src-results",
    "to": "lakeflow@in-direct",
    "flow": true
   },
   {
    "id": "e3",
    "from": "lakeflow",
    "to": "lakehouse",
    "flow": true
   },
   {
    "id": "e4",
    "from": "lakehouse",
    "to": "genie",
    "flow": true
   },
   {
    "id": "e5",
    "from": "app",
    "to": "genie"
   },
   {
    "id": "e6",
    "from": "app",
    "to": "fmapi",
    "flow": true
   },
   {
    "id": "e7",
    "from": "app",
    "to": "lakebase"
   },
   {
    "id": "e8",
    "from": "fmapi",
    "to": "mlflow"
   },
   {
    "id": "e9",
    "from": "jobs",
    "to": "fmapi"
   },
   {
    "id": "e10",
    "from": "user",
    "to": "app"
   },
   {
    "id": "e11",
    "from": "agent",
    "to": "mcp"
   },
   {
    "id": "e12",
    "from": "mcp",
    "to": "lakebase"
   },
   {
    "id": "e13",
    "from": "lakeflow",
    "to": "volume"
   }
  ]
 }
]
```
