# Access: the network is the only credential (don't silently revert)

Same model as Arbiter and Spice. A request whose TCP peer is in `100.64.0.0/10` (the tailnet) may
write; everyone else reads.

- Public: `GET /api/health` (carries `authed`), `GET /api/board`, `/cover/<id>`, the static page.
- Tailnet only: `PUT /api/board`. Other methods are 405.
- Judged on `client_address`, never `X-Forwarded-For` / `CF-Connecting-IP`. cloudflared runs on
  this machine, so the public tunnel arrives on loopback and is a stranger. Checked at launch with a
  forged XFF header through the public hostname: 403.
- Two named binds (127.0.0.1 and `tailscale ip -4`), never 0.0.0.0, so the socket proves origin.
  Without Tailscale the second bind is skipped and the site is read only for everyone.
- The owner's phone edits at the MagicDNS address `serve` prints (port 5008). The public hostname
  can't be the way in, even from a tailnet phone: it goes through the tunnel.
- No dev switch that opens writes (removed on review: one env var would make the public site
  writable). Test writes from a tailnet address.
- The page reads `authed` from `/api/board`; a visitor gets no drag or tap handlers and a "read
  only" mark. The server enforces it either way.
