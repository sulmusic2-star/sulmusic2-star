// The parts of the @vercel/blob API that site/api uses (put, get, head, del, list), on a Cloudflare
// R2 bucket. site/api/_store.js picks this up through globalThis.__351watchBlobShim, so the API
// handlers run unchanged on Cloudflare.
export function r2Blob(bucket) {
  const meta = (key, obj) => ({
    url: `r2://${key}`, downloadUrl: `r2://${key}`, pathname: key,
    contentType: obj?.httpMetadata?.contentType || 'application/octet-stream',
    contentDisposition: 'inline', cacheControl: 'private', uploadedAt: obj?.uploaded || new Date(),
    etag: obj?.etag || '', size: obj?.size ?? 0,
  });
  const suffix = () => [...crypto.getRandomValues(new Uint8Array(6))].map((b) => b.toString(16).padStart(2, '0')).join('');

  return {
    async put(pathname, body, opts = {}) {
      let key = pathname;
      if (opts.addRandomSuffix) key = key.replace(/(\.[^./]+)?$/, `-${suffix()}$1`);
      if (!opts.allowOverwrite && !opts.addRandomSuffix && (await bucket.head(key))) {
        throw new Error('BlobError: This blob already exists');
      }
      const value = typeof body === 'string' || body instanceof ArrayBuffer || ArrayBuffer.isView(body) || body instanceof ReadableStream
        ? body : JSON.stringify(body);
      const obj = await bucket.put(key, value, { httpMetadata: { contentType: opts.contentType || 'application/octet-stream' } });
      return meta(key, obj);
    },
    async get(pathname) {
      const obj = await bucket.get(pathname);
      if (!obj) return null;
      return {
        statusCode: 200, stream: obj.body,
        headers: new Headers({ 'content-type': obj.httpMetadata?.contentType || 'application/octet-stream' }),
        blob: meta(pathname, obj),
      };
    },
    async head(pathname) {
      const obj = await bucket.head(pathname);
      return obj ? meta(pathname, obj) : null;
    },
    async del(pathnames) {
      const keys = [].concat(pathnames);
      if (keys.length) await bucket.delete(keys);
    },
    async list({ prefix = '', cursor, limit = 1000 } = {}) {
      const page = await bucket.list({ prefix, cursor, limit: Math.min(limit, 1000) });
      return {
        blobs: page.objects.map((o) => meta(o.key, o)),
        hasMore: page.truncated,
        cursor: page.truncated ? page.cursor : undefined,
      };
    },
  };
}
