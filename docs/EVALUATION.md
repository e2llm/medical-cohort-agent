# Score a cohort against private synthetic truth

Use a dedicated stack or an empty set of medical indices. Use MedSynth **0.2.0**. A seed identifies a generation only in combination with the generator version, locale, profile and options. Historical samples can have different records from a fresh run with the same seed.

## Generate and index a paired dataset

```bash
medsynth --locale ar_SA --num-patients 50 --seed 42 \
  --output-dir output/sa --ground-truth-dir .private/sa-labels
bash scripts/demo_setup.sh --locale ar_SA --data-dir output/sa
```

Use `--no-embed` for structured-only evaluation. If the selected sources already contain a different dataset, prefer a new Compose project with separate volumes. Use `--replace-source` only on disposable data. Never pass the private directory to a model or data loader.

## Establish the workflow baseline

```bash
python3 -m scripts.evaluate --truth-dir .private/sa-labels --run-reference \
  --icd10 E11 --age-min 41
```

The reference run builds field maps from the registered schemas and executes a fresh workflow without calling the chat model. This isolates the execution layer. For this seed, **14 eligible records represent five people**. A structured run on Elastic 9.6.0 returned 10 eligible records representing all five, with zero false positives. The recall difference matters when a facility omits a requested field.

When configured with real embeddings, add a query to measure the additional review work. This makes an inference request. The local protocol fixture used in automated tests produces artificial vectors and cannot measure relevance.

```bash
python3 -m scripts.evaluate --truth-dir .private/sa-labels --run-reference \
  --icd10 E11 --age-min 41 --search-text 'مرضى السكري النوع الثاني'
```

### Observed on the packaged Saudi example

On Elastic 9.6.0, the command above used OpenAI `text-embedding-3-small` with 1,024 dimensions. The same five eligible patients were present in both result sets.

| Selection | Records returned | Eligible records found | Distinct people returned | Eligible people found |
|---|---:|---:|---:|---:|
| Strict | 10 | 10 of 14 | 5 | 5 of 5 |
| Including candidates | 15 | 10 of 14 | 10 | 5 of 5 |

In this example the extra review work recovered no additional eligible records. The omitted codes were in lab-only records. An embedding can retrieve a related note without establishing whether a particular code applies. Keep the groups separate and measure again for each question and model.

## Evaluate the agent separately

Ask the live agent to use the same ten sources and build a cohort using the exact code E11 and an inclusive minimum age of 41. If the new index is `cohort_sa_agent01`, run the following.

```bash
python3 -m scripts.evaluate --truth-dir .private/sa-labels --cohort sa_agent01 \
  --icd10 E11 --age-min 41
```

Pass the intended criteria, even when the model selected different ones. The evaluator never infers the intended population from the model's answer. Flags cover inclusive age bounds, gender, smoking and exact canonical condition, medication and ICD-10 labels. Repeating a list flag means alternatives. Different flags must all match. The scorer supports flat alternatives only. Use canonical local values instead of translated labels.

## How to read the report

- **Strict** measures records that matched through structured evidence. **Including candidates** also counts age overlaps, lower-confidence sources and semantic suggestions. The difference is the review burden.
- Precision is the share of returned items that meet the intended criteria. Recall is the share of eligible items recovered. A zero denominator produces `null`. Record eligibility uses the document's original date and MedSynth's age convention. Patient eligibility requires at least one eligible record.
- The report counts patients by private reference and checks reconstructed IDs separately. It also measures gender, smoking and the fraction of returned records whose age interval contains the true age. Missing values reduce coverage. The digital and OCR breakdown helps localize misses.
- Private joins use the original index and one-based NDJSON line number. The loader sets this number as the Elasticsearch document ID. The scorer verifies source digests stored at import, counts, locale and provenance against the manifest and rejects repeated or unknown rows. Keep the source indices immutable until evaluation finishes. Manual changes after import and older cohorts from a replaced dataset cannot be reliably detected from counts and metadata alone.

To compare writing styles, repeat the experiment with `--narrative-preset terse` and `--narrative-preset patient_story`, separate output and truth paths, and the same locale, seed and patient count. Check that the structured baseline stays fixed. Compare candidate recovery and false positives. The presets are experimental controls, not estimates of how real facilities write.
