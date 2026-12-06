/**
 * Production tenant read-only smoke (#2810; originally #2116-5, cron in #2118).
 *
 * Production is a set of per-tenant instances, each on its own domain
 * (Traefik sends `/api` to the tenant backend, everything else to the tenant
 * frontend). The tenant list comes from the PROD_SMOKE_TENANTS env var (the
 * repository secret of the same name in CI), because this repo is public and
 * must not carry customer domains.
 *
 * Format: entries separated by newlines or commas, each `label=https://base.url`.
 * The label is a short slug used in test titles. NEVER put URLs in test titles
 * or log lines: CI logs of a public repo are public (the workflow masks them).
 *
 * Anonymous-only, read-only GETs; no fixture accounts, no CRUD, no AI tokens.
 *
 * What this catches (per tenant):
 *   - Database down: /api/v1/courses is DB-backed (the old /health stayed 200
 *     while shared Postgres/Redis were down for 6 weeks).
 *   - Public settings / branding endpoint unreachable
 *   - /api/v1/health/ready (DB + Redis) failing, once the tenant runs an image
 *     that has it (skipped on 404)
 *   - Login page crashed or not rendered by the tenant frontend
 *   - Auth-bypass regression on protected endpoints (serious security bug)
 *
 * What this does NOT catch:
 *   - Auth flows / role-scoped behavior (persona suite on staging)
 *   - Anything that requires login
 */

import { expect, test } from '@playwright/test';

interface Tenant {
  label: string;
  base: string;
}

function parseTenants(raw: string | undefined): Tenant[] {
  const tenants: Tenant[] = [];
  for (const entry of (raw ?? '').split(/[\n,]/)) {
    const trimmed = entry.trim();
    if (!trimmed) continue;
    const eq = trimmed.indexOf('=');
    // Do not echo the entry in errors: it may contain a customer URL.
    if (eq <= 0) {
      throw new Error('PROD_SMOKE_TENANTS: each entry must look like "label=https://base.url"');
    }
    const label = trimmed.slice(0, eq).trim();
    const base = trimmed.slice(eq + 1).trim().replace(/\/+$/, '');
    if (!/^[A-Za-z0-9_-]+$/.test(label)) {
      throw new Error('PROD_SMOKE_TENANTS: labels may only contain letters, digits, "-" and "_"');
    }
    if (!/^https:\/\/[^\s/]+/.test(base)) {
      throw new Error(`PROD_SMOKE_TENANTS: entry "${label}" must use an https:// URL`);
    }
    tenants.push({ label, base });
  }
  return tenants;
}

const tenants = parseTenants(process.env.PROD_SMOKE_TENANTS);

if (tenants.length === 0) {
  test('@smoke tenant list is configured', () => {
    throw new Error(
      'PROD_SMOKE_TENANTS is empty: set the repository secret (see DEPLOY.md > Monitoring)',
    );
  });
}

for (const { label, base } of tenants) {
  test.describe(`tenant ${label}`, () => {
    test('@smoke courses list is served from the database', async ({ request }) => {
      // DB-backed check: GET /api/v1/courses returns a JSON array of
      // CourseListItem (may legitimately be empty on a fresh tenant).
      const res = await request.get(`${base}/api/v1/courses`);
      expect(res.status()).toBe(200);
      const body = await res.json();
      expect(Array.isArray(body)).toBe(true);
      for (const course of body.slice(0, 3)) {
        expect(course).toHaveProperty('id');
        expect(course).toHaveProperty('slug');
        expect(course).toHaveProperty('title_fr');
      }
    });

    test('@smoke public settings endpoint returns 200', async ({ request }) => {
      const res = await request.get(`${base}/api/v1/settings/public`);
      expect(res.status()).toBe(200);
      const body = await res.json();
      expect(body).toHaveProperty('settings');
      expect(body).toHaveProperty('branding');
    });

    test('@smoke readiness endpoint reports ready', async ({ request }) => {
      const res = await request.get(`${base}/api/v1/health/ready`);
      // TODO: remove this skip once every tenant runs an image with /health/ready.
      // A broken /api route is still caught by the courses check above.
      test.skip(res.status() === 404, 'readiness endpoint not deployed on this tenant yet');
      expect(res.status()).toBe(200);
      const body = await res.json();
      expect(body.status).toBe('ready');
    });

    test('@smoke protected user endpoint rejects anonymous', async ({ request }) => {
      const res = await request.get(`${base}/api/v1/users/me`);
      expect(res.status()).toBe(401);
    });

    test('@smoke protected admin endpoint rejects anonymous (auth-bypass sentinel)', async ({
      request,
    }) => {
      // Critical security check: if this ever returns 200, an auth-bypass
      // regression shipped to prod.
      const res = await request.get(`${base}/api/v1/admin/users?offset=0&limit=1`);
      expect(res.status()).toBe(401);
    });

    test('@smoke login page renders form', async ({ page }) => {
      await page.goto(`${base}/fr/login`);
      await expect(page.locator('input[name="identifier"]')).toBeVisible();
      await expect(page.locator('input[name="password"]')).toBeVisible();
    });
  });
}
