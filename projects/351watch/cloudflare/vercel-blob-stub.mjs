// Stand-in for @vercel/blob in the Cloudflare bundle. The worker always sets
// globalThis.__351watchBlobShim (R2) first, so this is never called.
const missing = () => { throw new Error('@vercel/blob is not used on Cloudflare; the R2 store is missing'); };
export const put = missing, get = missing, head = missing, del = missing, list = missing;
