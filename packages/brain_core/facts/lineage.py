"""Quando una `fact_key` puo' ritirare i valori di ALTRI documenti (SPEC: fact-key lineage guard).

Fino a qui bastava la stessa `fact_key` per la stessa persona: `_supersede_by_fact_key` non guardava ne' il documento, ne'
il periodo, ne' l'entita'. Va bene per le classi che hanno DAVVERO un solo valore alla volta (indirizzo di residenza,
datore di lavoro, data di nascita), ma il modello assegna la chiave a tutto cio' che «sembra singolare»: un IBAN, un
mandato di addebito, un numero di dossier, un animale, un veicolo. Persone e documenti diversi portano valori diversi e
COESISTENTI, e il ritiro li nasconde alla ricerca (restano sul disco, ma non si trovano piu').

Modalita' (`FACT_KEY_SUPERSEDE_MODE`):
  legacy   (default) comportamento di sempre.
  lineage  un valore ne ritira un altro solo se (a) la classe e' dichiarata «globale» (elenco sotto, estendibile con
           `FACT_KEY_GLOBAL_CLASSES`), oppure (b) i due vengono dallo STESSO documento (`source` + `source_doc_id`,
           entrambi noti). Altrimenti restano vivi tutti e due e il nuovo porta `fact_key_related` con gli id degli altri.

Puro: nessun I/O, collaudabile senza FastAPI, mem0 o Postgres.
"""
import hashlib
import os
import re
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

MODE_LEGACY, MODE_LINEAGE = "legacy", "lineage"
RELATED_CAP = 10

# Valori che una persona ha uno alla volta. Fuori da qui: IBAN (piu' conti), stipendio (un documento al mese: se si
# vuole il comportamento storico basta aggiungere salary_net_monthly & co. a FACT_KEY_GLOBAL_CLASSES), veicoli,
# assicurazioni, mandati, dossier, animali.
DEFAULT_GLOBAL_CLASSES = frozenset({
    "home_address", "employer", "job_title", "phone_mobile", "phone_landline", "email_primary",
    "date_of_birth", "place_of_birth", "nationality", "social_security_number", "tax_id",
    "id_card_number", "passport_number", "driving_licence_number", "blood_type",
})

# Nomi che compaiono nel prompt di distillazione (mem0-ingest): gli unici che i report possono mostrare per esteso.
# Qualunque altra chiave e' inventata dal modello e puo' contenere dati personali: nei report diventa `other_<hash>`.
PROMPT_VOCABULARY = frozenset(DEFAULT_GLOBAL_CLASSES | {
    "billing_address", "work_address", "salary_gross_monthly", "salary_net_monthly", "salary_gross_annual",
    "contract_type", "collective_agreement", "annual_leave_days", "bank_primary", "bank_iban", "payment_day_of_month",
    "credit_card_issuer", "mortgage_lender", "mortgage_monthly_payment", "rent_monthly", "residence_type",
    "landlord", "property_manager", "apartment_number", "surface_sqm", "move_in_date", "electricity_provider",
    "electricity_power_kva", "electricity_pdl_number", "gas_provider", "internet_provider", "water_provider",
    "health_insurer", "health_insurance_number", "general_practitioner", "known_allergy", "vehicle_model",
    "vehicle_plate", "vehicle_insurer", "vehicle_insurance_policy", "school_current", "study_programme",
    "student_number", "degree_obtained", "favorite_nutrition_brand", "favorite_protein_brand",
})

_AREA = re.compile(r"^(identity|contact|work|finance|housing|utilities|health|education)_")


def mode() -> str:
    return MODE_LINEAGE if os.getenv("FACT_KEY_SUPERSEDE_MODE", "").strip().lower() == MODE_LINEAGE else MODE_LEGACY


def key_class(fact_key: str) -> str:
    """`contact_home_address` e `home_address` sono la stessa classe."""
    k = (fact_key or "").strip().lower()
    return _AREA.sub("", k, count=1)


def global_classes() -> Set[str]:
    extra = {c.strip().lower() for c in os.getenv("FACT_KEY_GLOBAL_CLASSES", "").split(",") if c.strip()}
    return set(DEFAULT_GLOBAL_CLASSES) | {key_class(c) for c in extra}


def is_global(fact_key: str, classes: Optional[Iterable[str]] = None) -> bool:
    return key_class(fact_key) in (set(classes) if classes is not None else global_classes())


def class_label(fact_key: str) -> str:
    """Nome per i report: per esteso solo se e' nel vocabolario del prompt, altrimenti hash corto."""
    c = key_class(fact_key)
    if c in PROMPT_VOCABULARY:
        return c
    return "other_" + hashlib.sha256(c.encode()).hexdigest()[:6]


Lineage = Tuple[Optional[str], Optional[str]]


def lineage_of(source: Optional[str], doc: Optional[str]) -> Optional[Lineage]:
    """None se il documento non e' noto: un valore senza documento non e' mai «lo stesso documento» di niente."""
    s, d = (source or "").strip(), (doc or "").strip()
    return (s, d) if s and d else None


def same_lineage(a: Optional[Lineage], b: Optional[Lineage]) -> bool:
    return a is not None and b is not None and a == b


# riga candidata: (id, testo, valid_from, created_at, source, source_doc_id)
def select_for_supersession(rows: Sequence[Sequence], new: Optional[Lineage], fact_key: str,
                            active_mode: Optional[str] = None,
                            classes: Optional[Iterable[str]] = None) -> Tuple[List[Sequence], List[str]]:
    """Quali righe competono per «un solo valore vivo» e a chi collegare il nuovo come `related`.

    legacy o classe globale: tutte (come sempre), nessun collegamento.
    lineage e classe non globale: solo le righe dello stesso documento del nuovo; le altre restano vive e i loro id
    (al piu' RELATED_CAP) tornano come `related`. Con un documento nuovo sconosciuto nessuna riga compete.
    """
    m = active_mode or mode()
    if m != MODE_LINEAGE or is_global(fact_key, classes):
        return list(rows), []
    mine = [r for r in rows if same_lineage(new, lineage_of(r[4], r[5]))]
    mine_ids = {r[0] for r in mine}
    related = [str(r[0]) for r in rows if r[0] not in mine_ids][:RELATED_CAP]
    return (mine if len(mine) > 1 else []), related


_DATES = re.compile(r"\b\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}\b|\b(?:19|20)\d{2}\b")


def digit_signature(text: str) -> str:
    """Hash delle sole cifre del testo ('' se non ce ne sono): serve a dire «stessi numeri?» senza mostrare il testo.
    Date e anni sono tolti prima: una data di nascita riformulata o un «dal 2024» non sono un valore diverso."""
    d = re.sub(r"\D", "", _DATES.sub(" ", text or ""))
    return hashlib.sha256(d.encode()).hexdigest()[:12] if d else ""


def restore_bucket(loser_text: str, surv_text: Optional[str], loser_lin: Optional[Lineage], surv_lin: Optional[Lineage],
                   fact_key: str, same_person: bool = True, classes: Optional[Iterable[str]] = None,
                   surv_fact_key: Optional[str] = None) -> str:
    """Dove cadrebbe una riga ritirata se la regola `lineage` fosse stata in vigore. Mai il testo, solo il bucket."""
    if surv_text is None:
        return "skip_survivor_missing"
    if not same_person:
        return "skip_cross_person"
    if surv_fact_key is not None and (surv_fact_key or "").strip().lower() != (fact_key or "").strip().lower():
        return "skip_other_path"          # not retired by the fact_key rule (consolidation, review, reassignment)
    if is_global(fact_key, classes):
        return "keep_global_class"
    if same_lineage(loser_lin, surv_lin):
        return "keep_same_lineage"
    if (loser_text or "").strip() == (surv_text or "").strip():
        return "keep_same_text"
    a, b = digit_signature(loser_text), digit_signature(surv_text)
    if a and a == b:
        return "keep_same_digits"
    if not a and not b:
        return "undecidable_no_digits"
    return "restore_candidate"


def summarize(items: Iterable[Dict[str, str]]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for it in items:
        out.setdefault(it["bucket"], {})
        out[it["bucket"]][it["class"]] = out[it["bucket"]].get(it["class"], 0) + 1
    return out
