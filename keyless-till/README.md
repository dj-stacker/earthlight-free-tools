# Keyless Till 2.0

Keyless Till is a small, self-hosted Bitcoin payment server. It takes the part of a payment processor a small shop actually needs and runs it from one Python file on your own computer.

## What it does

- Gives every customer a fresh receive address, worked out from your wallet's **public** key (a zpub, ypub, xpub or output descriptor).
- Shows the customer a checkout page with the amount, a QR code and a live status that turns to "Paid" when the payment confirms.
- Sends the money straight to the wallet you already use (Sparrow, Electrum or a hardware wallet). There is nothing to sweep or transfer.
- Watches a free public block explorer (mempool.space, with blockstream.info as a fallback) for payments, optionally through Tor. No Bitcoin Core, no blockchain download, no account, no fees.
- Lets your website create payment requests through a small JSON API and hear about payments through a signed webhook.
- Accepts amounts in BTC, in sats, or in a currency such as CAD or USD. Currency amounts are converted at a price that two or more price sources must agree on.

## Who it is for

Small shops, artists and makers who want to take on-chain Bitcoin payments without handing their keys or their customers to a third party, and who are comfortable running a script.

## Requirements

- Windows, macOS or Linux.
- Python 3.8 or newer. Standard library only: there is nothing to pip install.
- Internet access to an Esplora block-explorer API. Tor is optional (put `127.0.0.1:9050` in Settings to send lookups through it).
- A wallet app that can show its public key and its receive addresses.

## How to run it from the script

1. Check the maths: `python3 keyless_till.py --selftest`. You should see `ALL PASS`. (The till also runs this check every time it starts and refuses to start if anything is off.)
2. Start it: `python3 keyless_till.py`, then open http://127.0.0.1:8088 in your browser.
3. Copy your wallet's public key. In Sparrow: open the wallet, go to Settings and copy the key under the keystore, or use Export for the output descriptor (better, because it records the address type). In Electrum: Wallet, Information, Master Public Key.
4. On the Wallets page, paste it and choose Preview. Compare address 0 with the first receive address in your wallet app. **They must match exactly.**
5. Leave "Skip addresses this wallet already used" ticked, then Add wallet.
6. Create a payment request and open it. That page is what your customer sees.

Other options:

- `--data-dir PATH` keeps the database somewhere other than `~/.keyless_till/`.
- `--admin-port`, `--checkout-port` and `--checkout-bind` change where it listens.
- `--test` runs offline tests of the watcher, webhooks and prices.
- `--install-service` (macOS only) starts the till at login and restarts it if it stops. `--uninstall-service` removes it.
- `--version` and `--help`.

## Safety notes

- **Use a watch-only public key only.** Never type recovery words or anything ending in "prv" into the till, a website, a chat or a cloud note. The till refuses seed phrases, extended private keys, WIF keys and raw private keys. If you ever pasted one anywhere online, move your funds to a freshly made wallet.
- **Check address 0** against your wallet when you add it. The real risk for any watch-only system is someone swapping in their own public key.
- **Test with a small amount first** before taking real orders.
- A separate account for the shop is neater. In Sparrow, "Add Account" creates account #1 from the same recovery words, so the shop gets its own address lane and your wallet never hands the same address to two people.
- The admin page listens only on 127.0.0.1 and must never be exposed. Only the checkout port (8089) should be reachable by customers, through a reverse proxy with HTTPS (nginx or Caddy) or a Tor onion service. The checkout port can only display existing payment requests.
- To manage a till on a remote server, use an SSH tunnel: `ssh -L 8088:127.0.0.1:8088 you@yourserver`, then browse to http://127.0.0.1:8088.
- Every so often, confirm that a recent invoice address appears in your wallet's address list.
- **Gap limit:** wallet apps stop looking after about 20 unused addresses in a row. The dashboard warns you at 15. Raise the gap limit in your wallet (Sparrow: wallet Settings, Advanced; Electrum console: `wallet.change_gap_limit(200)`).
- Back up `till.db`. It holds only public keys and invoice records, but it is your sales record.
- Keyless Till is provided as-is, with no warranty. On-chain payments only: no Lightning, refunds or multi-user stores.

## Connecting your website

Your site's server asks the till for a payment request and sends the customer to its checkout link. The API token is on the Settings page.

```python
import json, urllib.request

def create_bitcoin_payment(amount, label):
    req = urllib.request.Request(
        "http://127.0.0.1:8088/api/invoice",
        data=json.dumps({"amount": amount, "label": label}).encode(),
        headers={"Authorization": "Bearer " + TILL_TOKEN},
        method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)   # id, address, uri, checkout_url, ...

# amount accepts "0.001", "25000 sats" or "40 CAD"
```

If you set a webhook URL, the till POSTs a JSON notice each time a payment changes status, signed with HMAC-SHA256 in the `X-Till-Signature` header, and retries until your shop answers OK. Check the signature before trusting it, and re-read `GET /api/invoice/<id>` before shipping.

## Privacy

Nothing about you or your customers is sent to EarthLight. The till contacts the block explorers you choose (by default mempool.space and blockstream.info) to look up payments to your addresses, and, when you price in a currency, mempool.space, Coinbase and Kraken for the BTC price. Those services can see which addresses you are watching and, without Tor, your server's IP address. Webhooks go only to the URL you set.

## Third-party software

None. Keyless Till uses only the Python standard library (PSF licence). The QR encoder, RIPEMD-160 and all the address maths are written into the file. The self-test uses published Bitcoin test vectors (BIP44, BIP49, BIP84, BIP86), which are public test values, not real wallets.

## Licence

Free software, MIT licence, from EarthLight (earthlight.ca). Check your download is EarthLight's exact file at earthlight.ca/verify/
