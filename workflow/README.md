# Build Patient Cohort

This Elastic Workflow takes a research question translated into structured criteria and live field maps. The Medical Cohort Agent discovers the available indices, inspects mappings and sample values, and explains the proposed bindings and unresolved questions. The workflow runs the resulting plan deterministically.

## Setup

Run `python3 agent/setup.py` with the deployment options in the root README. Setup imports `build_cohort.yaml` and assigns it to the agent as a workflow tool. The target stack is Elastic 9.6. `semantic_enabled` and `embedding_inference_id` are deployment constants. When configured, `source_indices` restricts the workflow to the exact loaded source indices for the selected locale.

To import manually, enable Workflows in Kibana, create a workflow using `build_cohort.yaml`, save and enable it, and assign it to the agent as a Workflow tool. In a strict-only setup, set `semantic_enabled: false` before importing. For semantic retrieval, set `embedding_inference_id` to the endpoint that produced the indexed source vectors. See [Elastic Workflows](https://www.elastic.co/docs/explore-analyze/workflows) and [Workflow tools](https://www.elastic.co/docs/explore-analyze/ai-features/agent-builder/tools/workflow-tools).

## Inputs

Use string values for workflow inputs. Pass arrays as serialized JSON and omit unused optional inputs.

| Input | Required | Example |
| --- | --- | --- |
| `cohort_name` | Yes | `riyadh_t2d_run01` |
| `facilities` | Yes | JSON array of observed facility field maps |
| `conditions` | Optional | `["type 2 diabetes"]` |
| `age_min`, `age_max` | Optional | `60`, `80` |
| `gender` | Optional | `female` |
| `smoking` | Optional | `true` or `false` |
| `medications` | Optional | `["metformin"]` |
| `icd10` | Optional | `["E11.9"]` |
| `search_text` | Optional | The researcher’s question in its original language |
| `knn_facilities` | Optional | `[{"index_pattern":"medical_demo_visit","embedding_field":"text_embedding"}]` |

A flat criteria array gives alternatives. Nested arrays require a match in every group and give alternatives within each group. For example `[["type 2 diabetes"],["hypertension","high blood pressure"]]` asks for both conditions. Age bounds are inclusive. Use `age_min: "61"` for ages over 60 when measured in whole years. Every active criterion must be supported by the same source record for a strict match. Empty criteria arrays leave that criterion unset. String values are matched by whole-value equality after trimming and case folding. ICD-10 categories and subcodes use exact values, so include the intended codes explicitly.

### Facility map

The following example shows a hypothetical source with Arabic and English field values. The actual map and aliases come from live discovery.

```json
{
  "index_pattern": "medical_demo_visit",
  "display_name": "Example clinic",
  "f_patient_id": "mrn",
  "t_patient_id": "long",
  "patient_id_width": 10,
  "f_age": "age_band",
  "t_age": "keyword_range",
  "f_gender": "sex_label",
  "gender_aliases": {"أنثى": "female", "ذكر": "male"},
  "f_smoking": "tobacco",
  "smoking_aliases": {"مدخن": "true", "غير مدخن": "false"},
  "f_conditions": "مشكلات_صحية",
  "conditions_aliases": {"type 2 diabetes": ["سكري النوع الثاني", "T2DM"]},
  "f_medications": "العلاج",
  "medications_aliases": {"metformin": ["ميتفورمين"]},
  "f_icd10": "diagnosis_codes",
  "f_notes": "visit_notes",
  "f_date": "visit_date",
  "f_doc_type": "record_type",
  "caveats": "Age is documented as a band."
}
```

`index_pattern` and `display_name` are required. Use exact source indices from discovery when possible. The base workflow accepts a dedicated `medical_` index name or a scoped trailing `*`, such as `medical_example_*`. Scopes must be disjoint. An exact `source_indices` allowlist requires exact names. Use a fresh `cohort_name` of 1–64 lowercase letters, digits and underscores, beginning with a letter or digit. The workflow validates the request before creating the target and stops on an existing target. A failed execution after creation can leave a partial output index. Use a fresh name to run again.

Supported bindings are `f_patient_id`, `f_name`, `f_age`, `f_gender`, `f_smoking`, `f_conditions`, `f_medications`, `f_icd10`, `f_notes`, `f_department`, `f_diagnosis`, `f_date`, and `f_doc_type`. The workflow reads literal keys and dot paths through objects. An absent or empty binding represents an unavailable field. `f_doc_type` defaults to `doc_type`. Age may be an integer, a string integer, or a hyphen or dash range, including Arabic-Indic digits. A scalar age of `0` is valid. Malformed or unavailable ages provide no eligibility evidence. String IDs retain their text, including leading zeros and punctuation. Integral numeric IDs are rendered as strings. Supply `patient_id_width` to zero-pad digit-only IDs when a source uses a verified fixed width. `t_patient_id: float` also handles digit strings with an all-zero fractional suffix. `t_age` and `t_smoking` are descriptive type hints.

Bind to fields in `_source`. If a map supplies a `.keyword` multi-field and the raw parent field is present as a scalar or array, the workflow reads the parent and records that key in `source_field_map`. An active filter with no corresponding field binding in any source fails validation before index creation. A value alias requires a source field binding. Send the corresponding workflow input to activate a filter.

- `gender_aliases` maps a raw value to `male`, `female`, or `unknown`. `smoking_aliases` maps a raw value to `true`, `false`, or `unknown`. The canonical values are accepted directly. On a bound boolean field, Y/N and yes/no are also recognized case-insensitively after checking explicit aliases. Numeric codes require explicit aliases. The workflow retains the raw gender and smoking values alongside the normalized ones.
- `conditions_aliases`, `medications_aliases`, and `icd10_aliases` map a requested value to observed equivalent source labels. Use the exact requested value as the key and an array of source labels as its value. The normalized document retains the original source labels as arrays. Commas and other punctuation inside a value are preserved.
- `confidence: probable` lowers the confidence ceiling for a source, for example when its structured labels come from inconsistent OCR. Include a short `caveats` string with the reason. The default ceiling is `strict`.

## Eligibility and semantic retrieval

The structured pass reads each facility’s records, evaluates the criteria, and normalizes qualifying records into the new `cohort_<name>` index. Blank, malformed, unavailable, or unrecognized values exclude a record from the structured pass when they leave a requested criterion unsupported. An age interval outside the requested bounds is excluded. An interval that only partially overlaps the bounds yields a `probable` structured match when other criteria are supported. A fully contained interval can qualify for `strict`.

A narrative question alone cannot establish strict eligibility. The workflow rejects nonblank search text without a structured criterion before creating any index. Omit all criteria and text only for an intentional export of the selected sources.

The optional semantic pass runs with a nonblank `search_text` and a nonempty `knn_facilities` list when enabled in the deployment. Each entry must refer to an index or pattern already in `facilities`, and all entries must use the same embedding field. A single query retrieves up to 12 results across the selected sources using the configured embedding endpoint. The workflow reloads those original records and runs them through the same Painless normalization used in the structured pass. It discards a candidate when a known gender or smoking value contradicts the requested filter or when its recorded age lies entirely outside the requested bounds. Unknown values can remain for review. Both passes key the destination document on the source index and document ID. Create-only writes preserve an existing structured result if it also appears in the semantic results.

Semantic hits carry `match_confidence: probable`, `match_method: semantic`, and `knn_score`. The score measures similarity to the query. Review the structured fields and original record to verify each requested criterion. The workflow report includes `semantic_status` (`completed`, `disabled`, `not_requested`, or `failed`), `candidates_retrieved`, and the execution ID. A semantic search or reindex error yields `failed` and the final count still includes the completed structured writes. The structured pass fails the workflow if a source cannot be read or normalized.

## Results and provenance

The final `report_results` step includes exact document counts and a breakdown by confidence, facility, and method. Cardinality of `patient_id` estimates the number of distinct available IDs. A shared ID namespace across facilities is needed for a cross-facility patient estimate. Strict and probable counts are document counts, so a patient can appear in both groups through different records.

Each document includes `source_index`, `source_doc_id`, `source_facility`, and `source_field_map`. Use the `(source_index, source_doc_id)` pair to inspect the original record or join to separate evaluation records. `patient_id_raw`, `age_raw`, `age_min`, and `age_max` preserve values used in normalization. The `age` field displays the midpoint of a range. `evidence_snippet` provides a preview of the source notes when available, and `match_explanation` records why the document is in the result and any source caveats.

## Tests

Run `python3 -m pytest -q tests/test_workflow_cohort.py` to check the workflow definition. The same command runs the Painless behavior tests when `COHORT_TEST_ES_URL` points to a disposable Elasticsearch instance. If it requires basic authentication, set `COHORT_TEST_ES_USER` and `COHORT_TEST_ES_PASSWORD`. The tests create and remove uniquely named synthetic indices and exercise scope validation, aliases, range confidence, missing fields, source provenance, and create-only semantic writes.
