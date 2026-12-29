"""Eenmalige cloudcontrole voor eerste rijbewijs, Stadskantoor Den Bosch. Boekt niets."""
import os
import re
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import urllib.request
from playwright.sync_api import sync_playwright, expect

URL = 'https://s-hertogenbosch.mijnafspraakmaken.nl/?link=284b'
GRENS = date(2027, 3, 1)
LOCATIE = 'Stadskantoor, Wolvenhoek 1, Den Bosch'
STATE = Path('.monitor-state/status.json')
MAP = {m: n for n, m in enumerate('januari februari maart april mei juni juli augustus september oktober november december'.split(), 1)}
DATUM_RE = re.compile(r'\b(\d{1,2})\s+(' + '|'.join(MAP) + r')\s+(\d{4})\b', re.I)
TIJD_RE = re.compile(r'\b(?:[01]?\d|2[0-3]):[0-5]\d\b')

def lees_datum(tekst):
    match = DATUM_RE.search(tekst)
    if not match:
        raise ValueError('Onbekende datumopmaak')
    dag, maand, jaar = match.groups()
    return date(int(jaar), MAP[maand.lower()], int(dag))

def stuur(bericht, test=False):
    topic = os.environ.get('NTFY_TOPIC', '').strip()
    if not re.fullmatch(r'rijbewijs-[a-f0-9]{32}', topic):
        raise RuntimeError('NTFY_TOPIC ontbreekt of heeft een ongeldige vorm.')
    req = urllib.request.Request('https://ntfy.sh/' + topic, data=bericht.encode('utf-8'), method='POST', headers={'Title': 'Test rijbewijsmonitor' if test else 'Rijbewijs Den Bosch - afspraak beschikbaar', 'Priority': '4', 'Click': URL, 'Content-Type': 'text/plain; charset=utf-8'})
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError('ntfy heeft de melding niet geaccepteerd')
    except Exception:
        raise RuntimeError('Versturen via ntfy mislukt; controleer de verbinding en het secret.') from None
    print('Melding geaccepteerd door ntfy.', flush=True)

def bewaar(sleutel):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({'laatste': sleutel}), encoding='utf-8')
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write('state_changed=true\n')

def controleer(browser):
    context = browser.new_context(locale='nl-NL', timezone_id='Europe/Amsterdam')
    page = context.new_page()
    page.set_default_timeout(20000)
    try:
        page.goto(URL, wait_until='domcontentloaded', timeout=45000)
        # Deze handelingen komen uit jouw Playwright-opname.
        # Kies rechtstreeks het keuzerondje, niet het onderliggende SVG-icoon.
        page.get_by_role('radio', name='Persoonlijk aanvragen (').check()
        verder = page.get_by_role('button', name='Ga verder naar stap')
        for _ in range(3):
            verder.click()
        page.get_by_role('radio', name='Nee').check()
        for _ in range(2):
            verder.click()
        page.get_by_role('button', name='Stadskantoor Wolvenhoek 1,').click()
        # STOP bij stap 6. Er wordt nooit naar stap 7 doorgeklikt.
        page.get_by_text('Stap 6 - Locatie, datum en tijd', exact=False).wait_for(state='visible', timeout=30000)
        veld = page.locator("input[aria-autocomplete='none']:visible")
        expect(veld).to_have_count(1, timeout=30000)
        expect(veld).to_have_value(DATUM_RE, timeout=30000)
        datumtekst = veld.input_value()
        dag = lees_datum(datumtekst)
        # Lees alleen een werkelijk geselecteerde tijd uit de zichtbare keuzelijst.
        # Wacht totdat de tijdkeuze is gevuld, zonder een tijd aan te klikken.
        page.wait_for_function("""() => [...document.querySelectorAll('select')].some(s => s.getClientRects().length && /\\b(?:[01]?\\d|2[0-3]):[0-5]\\d\\b/.test(s.selectedOptions[0]?.textContent || ''))""", timeout=30000)
        tijden = page.locator('select:visible').evaluate_all("""els => els.map(s => s.selectedOptions[0]?.textContent?.trim() || '')""")
        gevonden = [TIJD_RE.search(t).group() for t in tijden if TIJD_RE.search(t)]
        if len(gevonden) != 1:
            raise ValueError(f'Tijdkeuze niet eenduidig: {tijden!r}')
        # Een dynamisch gewijzigde datum mag niet worden gecombineerd met een oude tijd.
        if veld.input_value() != datumtekst:
            raise ValueError('Datum veranderde tijdens uitlezen; volgende controle opnieuw proberen.')
        return dag, gevonden[0], datumtekst
    finally:
        context.close()

def main():
    nu = datetime.now(ZoneInfo('Europe/Amsterdam'))
    if nu.date() >= GRENS:
        print('Einddatum bereikt; geen controle meer.')
        return
    if os.environ.get('TEST_MELDING', '').lower() == 'true':
        stuur('Testmelding vanuit GitHub Actions. Dit is geen beschikbare afspraak.', test=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            dag, tijd, datumtekst = controleer(browser)
        finally:
            browser.close()
    nu = datetime.now(ZoneInfo('Europe/Amsterdam'))
    if dag < nu.date():
        raise ValueError('Datum uit het verleden; beschikbaarheid onbekend.')
    print(f'Eerste beschikbare afspraak: {datumtekst}, {tijd} | {LOCATIE}', flush=True)
    vorige = json.loads(STATE.read_text(encoding='utf-8')).get('laatste') if STATE.exists() else None
    if dag < GRENS:
        sleutel = f'{dag.isoformat()} {tijd}'
        if sleutel != vorige:
            stuur(f'Beschikbare afspraak: {datumtekst} om {tijd}\n{LOCATIE}\nGecontroleerd: {nu:%d-%m-%Y %H:%M:%S %Z}\n\nBoek zelf: {URL}\nDe plek kan ondertussen verdwijnen.')
            bewaar(sleutel)
        else:
            print('Deze afspraak is al gemeld.')
    else:
        print('Geen afspraak voor 1 maart 2027 gevonden op deze locatie.')
        if vorige is not None:
            bewaar(None)

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'CONTROLE MISLUKT (beschikbaarheid onbekend): {exc}', flush=True)
        raise SystemExit(1) from None
