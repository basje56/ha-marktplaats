# Handleiding Marktplaats voor Home Assistant

Deze handleiding is voor iedereen in huis die het Marktplaats-scherm gebruikt. Installeren staat in
de [README](README.md#installation).

> Onofficieel: dit hoort niet bij Marktplaats. Marktplaats kan de manier van zoeken op elk moment
> veranderen of blokkeren.

## Inhoud

- [Het scherm openen](#het-scherm-openen)
- [Focus of Volgen](#focus-of-volgen)
- [Een zoekopdracht maken](#een-zoekopdracht-maken)
- [De lijst met zoekopdrachten](#de-lijst-met-zoekopdrachten)
- [Resultaten](#resultaten)
- [Meldingen op je telefoon](#meldingen-op-je-telefoon)
- [Je profiel](#je-profiel)
- [Als iets niet werkt](#als-iets-niet-werkt)

## Het scherm openen

Kies **Marktplaats** in de zijbalk van Home Assistant, in de browser of in de Home Assistant-app.
Onderweg werkt het ook, via de manier waarop je Home Assistant normaal van buitenaf bereikt
(bijvoorbeeld Nabu Casa).

Iedereen ziet alleen de eigen zoekopdrachten, favorieten en weggegooide advertenties. Je profiel
wordt vanzelf aangemaakt als je het scherm voor het eerst opent.

## Focus of Volgen

Er zijn twee soorten zoekopdrachten:

| | **Focus** | **Volgen** |
| --- | --- | --- |
| Voor | iets wat je snel wilt hebben, zoals een koopje | rustig in de gaten houden |
| Hoe vaak zoeken | elke 5 tot 60 minuten (standaard 10) | elke 30 minuten tot 1 dag (standaard 30) |
| Melding op je telefoon | standaard aan | standaard uit |
| Hoeveel | **maximaal 5 actief, voor het hele huishouden samen** | onbeperkt |

Waarom maximaal 5? Zo blijft het aantal verzoeken aan Marktplaats laag. Dat is netjes tegenover
Marktplaats en verkleint de kans dat je geblokkeerd wordt. Het maximum staat vast en is niet aan te
passen. Is het vol, zet dan een andere focus-zoekopdracht op pauze of maak er een Volgen-zoekopdracht
van.

Gaat het rustiger? 's Nachts (23:00–7:00) zoekt alles minder vaak. Een Volgen-zoekopdracht die een
tijd niets vindt, zoekt ook geleidelijk minder vaak.

## Een zoekopdracht maken

Tik op **+ Nieuw** en vul in:

- **Marktplaats-zoeklink** (optioneel): zoek op marktplaats.nl met alle filters die je wilt
  (bijvoorbeeld Auto's › Skoda › Enyaq, bouwjaar, kilometerstand) en plak de link uit de adresbalk.
  Categorie, merk, model en filters worden overgenomen. Zoekterm en prijs uit de link worden
  ingevuld als je die velden hieronder leeg laat. Afstand stel je altijd hier in. Met een link met
  categorie mag de zoekterm leeg blijven.
- **Zoekterm**: zoals je ook op marktplaats.nl zou zoeken.
- **Uitsluiten**: woorden die niet in de advertentie mogen staan, gescheiden door komma's. Marktplaats
  sluit alleen het exacte woord uit, dus geef varianten apart op (bijvoorbeeld `kapot, defect`).
  Meerdere woorden tussen twee komma's tellen samen als één zin (bijvoorbeeld `voor onderdelen`).
- **Prijs van / Prijs tot**: leeg laten betekent geen grens.
- **Afstand (km)** of **Heel Nederland**. Voor afstand moet je postcode in je profiel staan
  (👤 rechtsboven).
- **Soort**: Focus of Volgen.
- **Zoeken elke (min)**: hoe vaak er gezocht wordt.
- **Actief**: uit = pauze. De zoekopdracht en de resultaten blijven bewaard.

Een nieuwe zoekopdracht onthoudt eerst wat er al op Marktplaats staat. Alleen wat daarna verschijnt,
telt als nieuw. Zo krijg je niet meteen tientallen meldingen.

Wijzigen of verwijderen doe je met **✎** naast de zoekopdracht.

## De lijst met zoekopdrachten

Bovenaan staan de tabbladen **Focus x/5**, **Volgen** en **♥** (favorieten).

Bij elke focus-zoekopdracht staat een rondje:

| Rondje | Betekenis |
| --- | --- |
| rustig knipperend | zoekt, niets nieuws |
| snel knipperend | er is iets nieuws |
| grijs | wacht even (Marktplaats gaf een fout of de dienst pauzeert) |

Verder zie je per zoekopdracht hoeveel nieuwe advertenties er zijn (vanaf 100 staat er **99+**) en
ongeveer hoeveel advertenties Marktplaats in totaal vindt.

**⚠ Brede zoekopdracht**: vindt Marktplaats meer dan 80 advertenties, dan kan er af en toe een nieuwe
advertentie gemist worden. Maak de zoekopdracht dan specifieker, bijvoorbeeld met een prijs,
afstand of woorden om uit te sluiten.

## Resultaten

Tik op een zoekopdracht om de advertenties te zien. Op de telefoon blijven titel en sortering
bovenaan staan terwijl je door de advertenties scrolt.

- **Nieuw**: een oranje puntje. Dat blijft staan tot je de zoekopdracht verlaat (terugknop,
  terugvegen of een andere zoekopdracht kiezen).
- **Sorteren**: Nieuwste, Prijs laag → hoog of Prijs hoog → laag. Advertenties zonder vaste prijs
  ("Bieden", "Zie omschrijving") staan bij sorteren op prijs onderaan.
- **Kenmerken**: onder de prijs staan de belangrijkste kenmerken, bij auto's bouwjaar,
  kilometerstand, brandstof en transmissie (bij andere spullen de staat, zoals "Gebruikt").
- **Prijs verlaagd**: is een advertentie goedkoper geworden sinds de add-on hem vond, dan staat de
  oude prijs doorgestreept naast de nieuwe, met hoeveel hij omlaag ging (bijvoorbeeld `↓ € 2.000`).
  Bij twee verlagingen na elkaar zie je de hele daling. Komt de prijs terug op het oude bedrag,
  dan verdwijnt de markering.
- **♥ Favoriet**: blijft bewaard. Alle favorieten staan ook op het tabblad ♥.
- **🗑 Weggooien**: de advertentie komt voor jou niet meer terug.
- **Nu zoeken**: zoekt zo snel mogelijk opnieuw. Verzoeken gaan altijd één voor één, dus het kan
  even duren.
- Tik op een advertentie om hem te openen op marktplaats.nl, of in de Marktplaats-app als die op je
  telefoon staat.

Advertenties die je hebt gezien en geen favoriet zijn, verdwijnen na een dag uit de lijst.

## Meldingen op je telefoon

Je krijgt een melding op elke telefoon waarop je in de **Home Assistant-app** bent ingelogd met je
eigen account. Er is niets in te stellen.

- Zet meldingen per zoekopdracht aan of uit met het **belletje** 🔔 / 🔕.
- Standaard: Focus aan, Volgen uit.
- Elke advertentie wordt maar één keer gemeld, ook als hij bij meerdere zoekopdrachten van jou hoort.
- Zijn er veel nieuwe tegelijk, dan krijg je er een paar los en één samenvatting.
- Tik op de melding om het Marktplaats-scherm te openen.
- **Prijsverlaging van een favoriet**: wordt een advertentie die je als ♥ favoriet hebt bewaard
  goedkoper, dan krijg je een melding met de nieuwe en de oude prijs. Dit staat altijd aan, ook
  als het belletje van de zoekopdracht uit staat. Elke nieuwe prijs wordt één keer gemeld.

Home Assistant kijkt elke minuut of er iets nieuws is. Een melding komt dus binnen ongeveer een
minuut nadat de zoekdienst de advertentie heeft gevonden.

## Je profiel

Tik op **👤** rechtsboven. Hier staat de **postcode van huis**, nodig voor zoeken op afstand. Pas je de
postcode aan, dan beginnen zoekopdrachten met een afstand opnieuw.

## Als iets niet werkt

**"De zoekdienst is niet bereikbaar. Draait de add-on?"**
Ga naar **Instellingen › Add-ons › Marktplaats search service** en controleer of hij gestart is.
Kijk anders op het tabblad *Logboek* van de add-on.

**Bij het toevoegen van de integratie is het adres leeg of fout**
Controleer eerst dat de add-on draait. Het adres is `http://<hostnaam>:5000`; de hostnaam staat op
de infopagina van de add-on (iets als `abcd1234-marktplaats`).

**Ik krijg geen meldingen**
- Staat het belletje bij die zoekopdracht aan (🔔)?
- Is de zoekopdracht actief?
- Ben je in de Home Assistant-app ingelogd met je **eigen** account, niet met dat van iemand anders?
- Staan meldingen van de Home Assistant-app aan in de instellingen van je telefoon, ook het kanaal
  **Marktplaats**?
- Een nieuwe zoekopdracht meldt pas iets als er ná het aanmaken een advertentie bij komt.

**Na een update zie ik het oude scherm**
Sluit de Home Assistant-app helemaal af (wegvegen uit de recente apps) en open hem opnieuw. In de
browser: pagina vernieuwen.

**⏸ tot ... bovenaan het scherm**
Marktplaats gaf een paar keer achter elkaar een fout. De zoekdienst wacht dan even en probeert het
daarna vanzelf opnieuw. Je hoeft niets te doen.

**Het maximum van 5 focus-zoekopdrachten is bereikt**
Dat geldt voor het hele huishouden samen. Zet een focus-zoekopdracht op pauze of maak er een
Volgen-zoekopdracht van.

Werkt het nog steeds niet? Meld het op
[GitHub › Issues](https://github.com/destiny1976/ha-marktplaats/issues), met wat je deed en wat er in
het logboek van de add-on staat.
