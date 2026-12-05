# Roadmap

Ideas for TCG Scanner beyond the next release. Nothing here is promised; the order can
change. Suggestions are welcome as issues.

## In the app

- **Deck builder** (in progress): a Decks tab with a search over all cards of a game,
  your own cards in colour and the ones you lack in grey, the deck rules of each game
  (Yu-Gi-Oh!: 40–60 main, up to 15 extra and side, 3 copies, banlist; Pokémon: 60
  cards, 4 copies) and export to `.ydk` and Pokémon TCG Live lists.
- **More card games**: One Piece, Magic, Lorcana, … (see the README on how to help).

Done: card details inside the saved PNGs, trade lists to export and compare, offline
mode.

## A website (later, maybe)

The idea: your Cards tab online, read-only. On the go you see which cards of which set
you have, which decks you built and what you offer for trade.

- **Accounts and profiles**: name, avatar, the games you collect, set progress
  ("Obsidian Flammen 142 / 197 ★").
- **Sync from the app**, as an extra switch: collection, decks and trade list go up;
  offline mode stays as it is. Card scans stay on your computer unless you choose
  otherwise.
- **Friends**: see your friends' trade lists and what they have that you need, with
  the same matching the app's trade lists use. No chat or deal-making on the site:
  people already talk on Discord.
- **Visibility** per part: private (default), friends or public.

### Proving that you own a card

The wish: a card on your profile is backed by a scan made with the app. The honest
limits:

- The details inside a saved PNG are information, not proof. The app is open source,
  so anyone can write the same details into any picture, or scan a friend's card.
- An app cannot keep a secret signing key from its own users, so signing the files
  does not help either.

What would help, roughly from cheap to strong:

1. **"Scanned with TCG Scanner"** as a label, not a guarantee. Cheap and still useful:
   a scan shows condition and printing better than a phone photo.
2. **Fresh scans only**: the site accepts a scan for a card only if it was made after
   the card was added, with a one-time code from the site printed or written on a
   note lying next to the card on the scanner. That shows someone had the card on
   their scanner at that moment, not that they still own it.
3. **Trust between people**: friends confirm completed trades, as on trading forums.

This needs a decision before any website work starts.

### What running a website means

A server (about 5–20 € a month plus a domain), logins with password reset and spam
protection, an imprint and privacy policy (GDPR in the EU: access, deletion, secure
storage), backups and security updates, and someone to handle reports. The site has
to keep running for years, or people lose their data.

The app's file formats (`tcgscanner/pngmeta.py`, `tcgscanner/trade.py`, the collection
workbook) are kept simple and documented, so a website can build on them later.
