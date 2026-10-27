/**
 * Shared connector configuration check.
 * A shared connector counts as configured only when at least one field holds a
 * value: an empty config with no required fields is NOT configured.
 */
export function sharedConfigured(config) {
  return Object.values(config || {}).some(v => v !== null && v !== undefined && String(v).trim() !== '');
}
