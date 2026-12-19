import crypto from 'node:crypto';

/**
 * Constant-time API key comparison to avoid timing side-channels.
 */
function keysMatch(provided, expected) {
  if (typeof provided !== 'string' || typeof expected !== 'string') {
    return false;
  }
  const a = Buffer.from(provided, 'utf8');
  const b = Buffer.from(expected, 'utf8');
  if (a.length !== b.length) {
    return false;
  }
  return crypto.timingSafeEqual(a, b);
}

/**
 * Express middleware that requires an `x-api-key` header matching `expectedKey`
 * (or one of several accepted keys if an array is passed).
 * If no non-empty key is configured, requests pass through for local dev/testing.
 */
export function createApiKeyMiddleware(expectedKeys) {
  const accepted = (Array.isArray(expectedKeys) ? expectedKeys : [expectedKeys]).filter(
    (k) => typeof k === 'string' && k.length > 0
  );

  return function requireApiKey(req, res, next) {
    if (accepted.length === 0) return next();
    const provided = req.header('x-api-key');
    if (typeof provided !== 'string' || !accepted.some((key) => keysMatch(provided, key))) {
      return res.status(401).json({ ok: false, error: 'Invalid or missing x-api-key.' });
    }
    return next();
  };
}
