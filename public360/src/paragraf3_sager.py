"""
paragraf3_sager.py

Oprettelse af § 3-natursager ("§ 3 Nye ejere af: ...") efter den aftalte
navngivning og KLE-klassifikation:

    Titel:  Vejnavn husnummer, postnummer by, [lokalitetsnavn,]
            matr.nr ejerlav (hovedhusmatriklen), sagstype
    KLE:    01.05.08 / 01.05.02 / 01.05.25 afhængigt af beskyttelsestype(r)
    Facet:  G01 Generelle sager

Både ArchiveType og ArchiveCode sendes som "recno:<Recno>", slået op ved
kørselstid i kodetabellerne "Noark Classification type" og
"Noark Classification code" (se find_archive_type / find_archive_code).
Kodetekst alene fejler for gruppekoder som "01.05" ("Invalid token or data
encountered! (01.05)"), fordi SIF's eget opslag ikke finder dem under typen.
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable, Optional

from public360.src.public360_client import (
    DocumentCategory,
    DocumentStatus,
    Public360Client,
)

CLASSIFICATION_TYPE_TABLE = "Noark Classification type"
CLASSIFICATION_CODE_TABLE = "Noark Classification code"
SUB_ARCHIVE_TABLE = "Noark Subarchive"  # "Hovedgruppe" i GUI'en

# Koder (ikke recnos) i CLASSIFICATION_TYPE_TABLE. I denne tenant er
# ArchiveType KLE-gruppen ("01.05.XX"), ikke "KLE" generelt.
KLE_GRUPPE_TYPE_KODE = "01.05.XX"  # Naturbeskyttelse
KLE_GRUPPE = "01.05"
FACET_TYPE_KODE = "Facet"
HANDLINGSFACET = "G01"  # Generelle sager
CASEHANDLER_ROLE = "Yderligere sagsbehandler"  # sagskontakt-rolle

_table_cache: dict[tuple[int, str], list[dict]] = {}


def _find_recno(client: Public360Client, table: str, kode: str, prefix: bool = False) -> str:
    """
    Slå en kode op i en kodetabel og returnér den som "recno:<Recno>".
    Med prefix=True matches koder, der starter med `kode` (bruges til
    "Noark Subarchive", hvor koden er fx "01 Fysisk planlægning og ...").

    Nogle koder findes som flere aktive rækker (fx 01.05.XX som både 300031
    og 500031) - formentlig en ældre og en nyere KLE-import. Så vælges den
    højeste recno, svarende til at de koder, der virker ved oprettelse
    (500708, 504849, 505096), alle ligger i 500xxx-serien. Tabellerne
    hentes én gang pr. klient.

    include_expired_values=True er nødvendigt: uden det returnerer 360 kun
    en delmængde af "Noark Classification code" (1322 af 5424 rækker), og
    fx 01.05.08 mangler, selvom den har IsExpired=False. Vi filtrerer
    derfor selv på IsExpired.
    """
    key = (id(client), table)
    if key not in _table_cache:
        result = client.get_code_table_rows(table, include_expired_values=True)
        _table_cache[key] = result.get("CodeTableRows", [])
    matches = [
        row["Recno"]
        for row in _table_cache[key]
        if (row.get("Code", "").startswith(kode) if prefix else row.get("Code") == kode)
        and not row.get("IsExpired")
    ]
    if not matches:
        raise LookupError(f'"{kode}" findes ikke i "{table}".')
    return f"recno:{max(matches)}"


def find_archive_type(client: Public360Client, kode: str) -> str:
    """ArchiveType ud fra kode, fx "01.05.XX" eller "Facet"."""
    return _find_recno(client, CLASSIFICATION_TYPE_TABLE, kode)


def find_archive_code(client: Public360Client, kode: str) -> str:
    """ArchiveCode ud fra kode, fx "01.05", "01.05.08" eller "G01"."""
    return _find_recno(client, CLASSIFICATION_CODE_TABLE, kode)


def find_sub_archive(client: Public360Client, hovedgruppe: str) -> str:
    """SubArchive ("Hovedgruppe") ud fra KLE-hovedgruppe, fx "01"."""
    return _find_recno(client, SUB_ARCHIVE_TABLE, f"{hovedgruppe} ", prefix=True)


class Beskyttelse(Enum):
    """Beskyttelsestype -> (tekst i titlen, KLE-emnenummer)."""

    # BESKYTTET_NATUR =               ("Beskyttet natur",                                     "01.05.08") # Beskyttede naturtyper
    # AABESKYTTELSESLINJE =           ("Ejendom inden for åbeskyttelseslinjen",               "01.05.02") # Åbeskyttelseslinjer
    # FORTIDSMINDEBESKYTTELSESLINJE = ("Ejendom inden for Fortidsmindebeskyttelseslinjen",    "01.05.02") # Fortidsmindebeskyttelseslinje
    # STEN_OG_JORDDIGE =              ("Ejendom med beskyttet sten- og jorddige",             "01.05.25") # Beskyttede sten- og jorddiger

    BESKYTTET_NATUR =               ("Beskyttede naturtyper",           "01.05.08")
    AABESKYTTELSESLINJE =           ("Åbeskyttelseslinjer",             "01.05.02")
    FORTIDSMINDEBESKYTTELSESLINJE = ("Fortidsmindebeskyttelseslinje",   "01.05.02")
    STEN_OG_JORDDIGE =              ("Beskyttede sten- og jorddiger",   "01.05.25")

    @property
    def tekst(self) -> str:
        return self.value[0]

    @property
    def kle(self) -> str:
        return self.value[1]

    @classmethod
    def from_text(cls, tekst: str) -> "Beskyttelse":
        for b in cls:
            if b.tekst == tekst:
                return b
        raise ValueError(f"Ukendt beskyttelsestype: {tekst!r}")

@dataclass
class Ejendom:
    adresse: str  # fx "Nævervejen 25, 4700 Næstved"
#    matrikelnummer: str  # hovedhusmatriklen, fx "517k"
    ejerlav: str  # fx "Næstved By, Næstved"
    # Angives bfe_nummer, knyttes ejendommen til sagen (se find_or_create_estate).
    bfe_nummer: Optional[int] = None
    ejendomstype: str = "SFE"  # kode i "code table: Estate type": SFE, BPFG, Ejerlejlighed, BPV


def find_or_create_estate(client: Public360Client, ejendom: Ejendom) -> int:
    """
    Find ejendommen i 360 ud fra BFE-nummer og returnér dens Recno. Findes
    den ikke, oprettes den med BFE-nummer, adresse og ejendomstype.

    360 gemmer BFE-nummeret i feltet BuildingNumber. Eksisterende ejendomme
    har intet ExternalId, så der søges på BuildingNumber for ikke at oprette
    dubletter; nye ejendomme får BFE-nummeret som ExternalID.
    """
    found = client.get_estates(BuildingNumber=ejendom.bfe_nummer).get("Estates") or []
    if found:
        return found[0]["Recno"]

    result = client.synchronize_estate(
        external_id=str(ejendom.bfe_nummer),
        Type=ejendom.ejendomstype,
        BuildingNumber=ejendom.bfe_nummer,
        Address={
            "StreetAddress": f"{ejendom.vejnavn} {ejendom.husnummer}",
            "ZipCode": ejendom.postnummer,
            "ZipPlace": ejendom.by,
            "Country": "DNK",
        },
    )
    return result["Recno"]


def byg_titel(ejendom: Ejendom, beskyttelser: Iterable[Beskyttelse], prefix:str=None) -> str:
    """
    Fx: "Næstvedvej 25, 4700 Næstved, Moserup, 517k Næstved By, Næstved,
    § 3 Nye ejere af: Beskyttet natur/Ejendom med beskyttet sten- og jorddige"
    """
    dele = []
    if prefix is not None:
        dele.append(prefix)

    dele.append(f"{ejendom.adresse}")
        
#    dele.append(f"{ejendom.matrikelnummer} {ejendom.ejerlav}")
    dele.append("§ 3 Nye ejere af: " + "/".join(b.tekst for b in beskyttelser))
    return ", ".join(dele)


def byg_archive_codes(
    client: Public360Client, beskyttelser: Iterable[Beskyttelse]
) -> list[tuple[str, str]]:
    """
    Samme mønster som eksisterende 01.05.08-sager: gruppen "01.05", så
    KLE-emnerne (uden dubletter, da å- og fortidsmindebeskyttelseslinjen
    begge er 01.05.02), og til sidst handlingsfacetten. create_case sætter
    Sort ud fra listens rækkefølge.
    """
    gruppe_type = find_archive_type(client, KLE_GRUPPE_TYPE_KODE)
    facet_type = find_archive_type(client, FACET_TYPE_KODE)
    # 360-GUI'en læser ArchiveCodes positionelt: Sort 1 = Gruppe,
    # Sort 2 = Emneord, Sort 3 = Facet. Facetten skal derfor stå på plads 3;
    # ekstra emner kommer bagefter (gemmes på sagen, men vises ikke i GUI'en).
    emner = list(dict.fromkeys(b.kle for b in beskyttelser))
    gruppe = (gruppe_type, find_archive_code(client, KLE_GRUPPE))
    facet = (facet_type, find_archive_code(client, HANDLINGSFACET))
    return (
        [gruppe, (gruppe_type, find_archive_code(client, emner[0])), facet]
        + [(gruppe_type, find_archive_code(client, kode)) for kode in emner[1:]]
    )


def opret_paragraf3_sag(
    client: Public360Client,
    ejendom: Ejendom,
    beskyttelser: list[Beskyttelse],
    responsible_recno: int,
    responsible_enterprise_recno: Optional[int] = None,
    casehandler_recno: Optional[int] = None,
    case_type: str = "Geosag",
    status: str = "recno:300001",
    access_code: Optional[str] = "O",
    external_id: Optional[str] = None,
    title_prefix:str=None,
    documents: Optional[list[str]] = None,
    document_category: str = DocumentCategory.INTERNT,
    document_status: str = DocumentStatus.K,
) -> dict:
    """
    Args:
        responsible_recno: Recno på den ansvarlige person.
        responsible_enterprise_recno: Recno på den ansvarlige enhed/center
            (fx CKO). Find den med client.get_enterprises(name="CKO").
            None lader 360 vælge den ansvarlige persons egen enhed.
        casehandler_recno: Recno på en ekstra sagsbehandler, som tilføjes
            sagen som kontakt med rollen CASEHANDLER_ROLE.
        case_type: Sagstype som kode (fx "Geosag") eller "recno:<n>".
        access_code: Adgangskode som kode - "O" er Weblager i prod
            ("code table: Access code", recno 0). "W" findes ikke i prod.
        documents: Stier til filer, der uploades til sagen efter oprettelse
            - ét 360-dokument pr. fil, med filnavnet som titel. Filformatet
            slås op som recno (se Public360Client.find_file_format).
        document_category: Dokumentkategori, fx DocumentCategory.INTERNT.
        document_status: Journalstatus, fx DocumentStatus.K (Kladde).

    Returns:
        CreateCase-resultatet (CaseNumber, Recno, ...) plus "Documents":
        listen af CreateDocument-resultater (tom uden documents).
    """
    if not beskyttelser:
        raise ValueError("Mindst én beskyttelsestype skal angives.")

    contacts = None
    if casehandler_recno:
        contacts = [
            {"Role": CASEHANDLER_ROLE, "ReferenceNumber": f"recno:{casehandler_recno}"}
        ]

    estate_recnos = None
    if ejendom.bfe_nummer:
        estate_recnos = [find_or_create_estate(client, ejendom)]

    # Tjek filerne før sagen oprettes, så en forkert sti ikke efterlader
    # en sag uden dokumenter.
    filer = [Path(d) for d in documents or []]
    mangler = [str(f) for f in filer if not f.is_file()]
    if mangler:
        raise FileNotFoundError(f"Filer findes ikke: {', '.join(mangler)}")

    result = client.create_case(
        title=byg_titel(ejendom, beskyttelser, prefix=title_prefix),
        responsible_recno=responsible_recno,
        archive_codes=byg_archive_codes(client, beskyttelser),
        case_type=case_type,
        status=status,
        access_code=access_code,
        external_id=external_id,
        sub_archive=find_sub_archive(client, KLE_GRUPPE.split(".")[0]),
        responsible_enterprise_recno=responsible_enterprise_recno,
        contacts=contacts,
        estate_recnos=estate_recnos,
    )
    ## attach documents to the case if provided
    # CreateCase tager ikke filer; hvert dokument oprettes bagefter med
    # DocumentService/CreateDocument på sagens CaseNumber.
    result["Documents"] = [
        client.create_document(
            title=fil.name,
            case_number=result["CaseNumber"],
            filepath=fil,
            category=document_category,
            status=document_status,
            responsible_recno=responsible_recno,
        )
        for fil in filer
    ]

    return result