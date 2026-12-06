# Landing page for the apex domain (#2812)

A static, JavaScript-free page (French at `/`, English at `/en/`) served by
nginx behind the production Traefik. It replaces the registrar parking page
on the apex domain and redirects the legacy `app.` host to the apex.

```
site/index.html      French home page (default)
site/en/index.html   English home page
site/styles.css      shared styles (system fonts, no external requests)
site/favicon.ico, site/icon.svg   copied from frontend/app and frontend/public
nginx.conf           headers (CSP, nosniff, ...), gzip, cache rules
docker-compose.yml   nginx + Traefik labels, log caps, restart policy
```

## Deploy (owner steps)

Order matters: Let's Encrypt validates over HTTP-01, so DNS must already
point at the host when the container starts. Repeated failed validations hit
Let's Encrypt rate limits.

1. **DNS at the registrar**
   - `A` record for the apex (`sira-donnia.org`) -> `94.250.201.110`.
   - `www`: `CNAME` to the apex, or an `A` record to `94.250.201.110`.
   - Remove the registrar's parking page / URL forwarding for the apex and `www`.
   - `app.sira-donnia.org` must also resolve to `94.250.201.110`
     (it probably already does; the redirect router needs it).
2. **Wait for propagation** and check from outside the host:
   `dig +short sira-donnia.org www.sira-donnia.org app.sira-donnia.org`
   must print `94.250.201.110` for all three.
3. **Copy the folder** to the production host, e.g.
   `scp -r infrastructure/landing deploy@94.250.201.110:/home/deploy/landing`
4. **Check the legacy app is stopped**: `docker ps` must not list
   `etutor-frontend`. It declares a router for the `app.` host
   (`docker-compose.prod.sira-donnia.yml`); the redirect router here has an
   explicit priority of 100 so it wins, but do not run both on purpose.
5. **Start it** (the external `proxy` network already exists there):
   `cd /home/deploy/landing && docker compose up -d`
6. **Verify**
   - `curl -sI https://sira-donnia.org | head -5` -> `200`
   - `curl -sI https://app.sira-donnia.org` -> `302`, `location: https://sira-donnia.org/`
   - Certificate issuer:
     `echo | openssl s_client -connect sira-donnia.org:443 -servername sira-donnia.org 2>/dev/null | openssl x509 -noout -issuer -dates`
     must show Let's Encrypt (not `TRAEFIK DEFAULT CERT`). Repeat for `www.`.
   - **Required before announcing the site:** `curl -sI http://sira-donnia.org`
     must redirect to https. This compose adds no HTTP->HTTPS router, because
     the existing production compose does not either, and the Traefik static
     config is not in the repo. If it does not redirect (404), add an
     entrypoint-level redirection in Traefik, or a `web` router with a
     `redirectscheme` middleware here.

If the certificate is the Traefik default one, check
`docker logs <traefik container>` for ACME errors. ACME retries are done by
Traefik, not by this container: fix DNS first. To stop retries for one host,
temporarily remove it from the router rule in `docker-compose.yml`.

## Not included (owner decision)

The issue also mentions 3-4 screenshots and a link to a demo tenant. Both are
deferred until the owner picks a demo tenant; no tenant domain is hard-coded
in this public repo. Run `docker run --rm -v $PWD/nginx.conf:/etc/nginx/conf.d/default.conf:ro nginx:1.27-alpine nginx -t`
once before the first deploy (nginx.conf was only read by hand, never run).

## Editing the content later

Edit `site/index.html` and `site/en/index.html` (keep the two in step), then
copy the changed files to `/home/deploy/landing/site/` on the host. The site
folder is mounted read-only and nginx reads files on each request, so no
restart is needed. HTML is served with `Cache-Control: no-cache`; CSS and
icons are cached for one day.

For `nginx.conf` or `docker-compose.yml` changes, run
`docker compose up -d` again (or `docker compose restart landing` for nginx.conf).

Rules for the copy: no JavaScript, no external fonts/CDNs/trackers (the CSP
is `default-src 'self'`), and only claims that are true of the shipped
product. Do not add customer names, statistics, uptime or performance
numbers, or compliance/certification claims without evidence.

## Notes

- The legacy single-tenant app also declared a router for the `app.` host in
  `docker-compose.prod.sira-donnia.yml`. It is stopped on purpose. If it is
  ever started again, the two routers will compete for that host.
- `api.sira-donnia.org` still returns a Traefik 404; it is out of scope here.
