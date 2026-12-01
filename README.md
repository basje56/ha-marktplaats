# Marktplaats for Home Assistant (unofficial)

Follow searches on [marktplaats.nl](https://www.marktplaats.nl) from Home Assistant: a
**Marktplaats panel in the sidebar** for every user in your household, and a **push
notification on your phone** (Home Assistant app) when something new shows up.

*Nederlands: volg zoekopdrachten van Marktplaats in Home Assistant. Iedereen in huis krijgt een
eigen scherm in de zijbalk, en een melding op de telefoon zodra er iets nieuws is. Het scherm is
Nederlandstalig. **[Handleiding (Nederlands)](HANDLEIDING.md)**: gebruik en wat te doen als iets
niet werkt.*

> **Unofficial.** Not affiliated with or endorsed by Marktplaats or Adevinta. It uses the same
> search requests as the website, through the open source
> [`marktplaats`](https://github.com/jensjeflensje/marktplaats-py) library. Marktplaats can change
> or block that at any time, and automated use may be against their terms. Use it for personal
> use, at your own risk.

## What you get

- **Panel in the sidebar** (also in the Home Assistant app, also away from home through your usual
  remote access such as Nabu Casa). Follows your Home Assistant theme, light and dark.
- **Every Home Assistant user has their own searches**, favourites and hidden listings.
- Two kinds of searches:

  | Kind | Interval | Push notification |
  | --- | --- | --- |
  | **Focus** | 5–60 min (default 10) | on by default |
  | **Volgen** (follow) | 30 min – 1 day | off by default |

  Toggle notifications per search with the bell.
- Search term, words to exclude, price range, distance from your postcode (or all of the
  Netherlands), sort by newest or price, ♥ favourites, 🗑 hide.
- New listings are marked until you leave the search.

### Polite by design

The search service is the only part that talks to marktplaats.nl, and it does so calmly:

- **At most 5 active Focus searches per installation**, for the whole household. This is fixed on
  purpose and cannot be changed in the settings.
- One request at a time, at least 20 seconds apart, at most 150 per hour, with random variation.
- Slower at night, slower for Volgen searches that find nothing, and it backs off when
  marktplaats.nl has trouble.
- Identical searches by several people are fetched once.

## How it works

```
Phone / browser ──► Home Assistant (panel + integration) ──► search service add-on ──► marktplaats.nl
```

There are two parts, both in this repository:

1. **Add-on "Marktplaats search service"** runs the searches and remembers what is new. It has no
   open port: only Home Assistant can reach it.
2. **Integration "Marktplaats"** adds the panel, gives every Home Assistant user a profile in the
   search service and sends the push notifications.

## Installation

Requires Home Assistant OS or Supervised (for the add-on). Running Home Assistant in Docker? See
[Without add-ons](#without-add-ons).

The buttons below open the right page in your own Home Assistant
([My Home Assistant](https://my.home-assistant.io/)).

### 1. The add-on

[![Add the add-on repository to your Home Assistant.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fdestiny1976%2Fha-marktplaats)

1. Click the button, or go to **Settings → Add-ons → Add-on store → ⋮ → Repositories** and add
   `https://github.com/destiny1976/ha-marktplaats`.
2. Install **Marktplaats search service** and start it. The first install builds the add-on on your
   machine, which can take a few minutes.

### 2. The integration

[![Open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=destiny1976&repository=ha-marktplaats&category=integration)

With HACS: click the button, or **HACS → ⋮ → Custom repositories** and add
`https://github.com/destiny1976/ha-marktplaats` as type **Integration**. Install **Marktplaats**,
restart Home Assistant.

Without HACS: copy `custom_components/marktplaats` to `<config>/custom_components/marktplaats` and
restart Home Assistant.

### 3. Set up

[![Add the Marktplaats integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=marktplaats)

Click the button, or **Settings → Devices & services → Add integration → Marktplaats.** The address
of the add-on is filled in for you. Optionally enter your postcode, used for searches within a distance; everyone can
change it later in their own profile (👤 in the panel).

**Marktplaats** now appears in the sidebar for every user. How to use it, and what to do when
something does not work: see the [Handleiding](HANDLEIDING.md) (in Dutch).

### Notifications

Notifications go to every phone on which that person is logged in to the Home Assistant app
(`notify.mobile_app_*`). Nothing to set up. A new search first remembers what is already there, so
you are only notified about listings that appear afterwards.

### Without add-ons

Run the search service yourself (Python 3.12+), on a machine that only Home Assistant can reach:

```
cd marktplaats_service/app
pip install -r requirements.txt
MP_DB_PATH=./data/marktplaats.db python run.py   # listens on port 5000
```

Then enter `http://<that machine>:5000` when you add the integration. The service has no login,
so do not expose port 5000 to your network or the internet.

## Development

```
pip install -r marktplaats_service/app/requirements.txt pytest
pytest tests
```

## License

MIT, see [LICENSE](LICENSE).
