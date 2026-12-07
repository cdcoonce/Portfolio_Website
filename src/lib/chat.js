// @ts-check
/**
 * Chat client for Charles's AI assistant.
 * Pure logic + network call ported verbatim from the previous vanilla site
 * (WebContent/js/chat.js) so the existing Lambda integration and its tests
 * carry over unchanged. The React <AskAI> island consumes these functions.
 */

'use strict';

/** Rate limit configuration. */
export const RATE_LIMIT_CONFIG = {
  MAX_REQUESTS: 25,
  WINDOW_MS: 60 * 60 * 1000, // 1 hour
  STORAGE_KEY: 'chat_rate_limit',
};

/** Lambda Function URL for the assistant backend. */
export const LAMBDA_URL = 'https://a4qby7o6wqmq7rpb6rorezbc7u0tsyhc.lambda-url.us-west-1.on.aws/';

/**
 * Gets non-expired request timestamps from storage.
 * @param {Storage} [storage=localStorage]
 * @returns {number[]}
 */
const getValidTimestamps = (storage = localStorage) => {
  try {
    const raw = storage.getItem(RATE_LIMIT_CONFIG.STORAGE_KEY);
    if (!raw) return [];
    const timestamps = JSON.parse(raw);
    const cutoff = Date.now() - RATE_LIMIT_CONFIG.WINDOW_MS;
    return timestamps.filter((/** @type {number} */ t) => t > cutoff);
  } catch {
    return [];
  }
};

/**
 * Checks if the user has exceeded the rate limit.
 * @param {Storage} [storage=localStorage]
 * @returns {boolean}
 */
export const isRateLimited = (storage = localStorage) =>
  getValidTimestamps(storage).length >= RATE_LIMIT_CONFIG.MAX_REQUESTS;

/**
 * Records a new request timestamp in storage.
 * @param {Storage} [storage=localStorage]
 */
export const recordRequest = (storage = localStorage) => {
  const timestamps = getValidTimestamps(storage);
  timestamps.push(Date.now());
  storage.setItem(RATE_LIMIT_CONFIG.STORAGE_KEY, JSON.stringify(timestamps));
};

/**
 * Returns the number of remaining requests in the current window.
 * @param {Storage} [storage=localStorage]
 * @returns {number}
 */
export const getRemainingRequests = (storage = localStorage) =>
  Math.max(0, RATE_LIMIT_CONFIG.MAX_REQUESTS - getValidTimestamps(storage).length);

/** Link targets allowed in an anchor: http(s) and mailto, case-insensitive. */
const SAFE_LINK_TARGET = /^(?:https?:\/\/|mailto:)/i;
/** Whitespace or control characters make a target unsafe to place in an href. */
const UNSAFE_TARGET_CHARS = /[\s\u0000-\u001f\u007f-\u009f]/;
/** Private-use placeholder wrapper for already-built anchors. */
const PLACEHOLDER = '\u0001';

/**
 * Escapes text for HTML, including attribute-context quotes.
 * @param {string} text
 * @returns {string}
 */
const escapeHtml = (text) =>
  text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');

/**
 * Builds an anchor for an already-escaped target, or null when the target is
 * not an allowed scheme or contains whitespace/control characters.
 * @param {string} escapedTarget
 * @param {string} innerHtml
 * @returns {string | null}
 */
const buildAnchor = (escapedTarget, innerHtml) => {
  const target = escapedTarget.trim();
  if (!SAFE_LINK_TARGET.test(target) || UNSAFE_TARGET_CHARS.test(target)) return null;
  return `<a href="${target}" target="_blank" rel="noopener noreferrer">${innerHtml}</a>`;
};

/**
 * Converts a small subset of markdown to HTML for assistant messages.
 * The output is injected with dangerouslySetInnerHTML, so everything is
 * escaped first and only http(s)/mailto targets ever become anchors.
 * @param {string} text
 * @returns {string} HTML string.
 */
export const renderAssistantMarkdown = (text) => {
  /** @type {string[]} */
  const anchors = [];
  const stash = (/** @type {string} */ html) => {
    anchors.push(html);
    return `${PLACEHOLDER}${anchors.length - 1}${PLACEHOLDER}`;
  };

  // Links become placeholders first so bold/italic cannot touch a target and a
  // bare URL inside a produced anchor is never linked a second time.
  const withLinks = escapeHtml(text.replace(/\u0001/g, ''))
    .replace(/\[([^\]]+)\]\(([^)]+)\)/g, (whole, label, target) => {
      const anchor = buildAnchor(target, label);
      return anchor ? stash(anchor) : label;
    })
    .replace(/https?:\/\/(?:(?!&quot;|&#39;|&lt;|&gt;)[^\s])+/gi, (url) => {
      const anchor = buildAnchor(url, url);
      return anchor ? stash(anchor) : url;
    });

  return withLinks
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    .replace(/\n/g, '<br>')
    .replace(/\u0001(\d+)\u0001/g, (whole, index) => anchors[Number(index)]);
};

/** Thrown by {@link sendMessage} when the backend answers HTTP 429. */
export class RateLimitError extends Error {
  /**
   * @param {number | null} retryAfterSeconds - Parsed Retry-After header, or null.
   */
  constructor(retryAfterSeconds = null) {
    super('Too many requests');
    this.name = 'RateLimitError';
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

/**
 * Parses a Retry-After header value given in seconds.
 * @param {string | null | undefined} value
 * @returns {number | null}
 */
const parseRetryAfterSeconds = (value) =>
  typeof value === 'string' && /^\s*\d+\s*$/.test(value) ? parseInt(value, 10) : null;

/**
 * Sends the conversation to the Lambda function and returns the reply text.
 * @param {Array<{role: string, content: string}>} messages - Conversation history.
 * @param {Object} [options]
 * @param {string} [options.apiUrl=LAMBDA_URL]
 * @param {typeof fetch} [options.fetchFn]
 * @returns {Promise<string>}
 * @throws {RateLimitError} On HTTP 429.
 * @throws {Error} On other non-OK status or transport failure.
 */
export const sendMessage = async (messages, { apiUrl = LAMBDA_URL, fetchFn } = {}) => {
  const doFetch = fetchFn || globalThis.fetch;
  const response = await doFetch(apiUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ messages }),
  });

  if (response.status === 429) {
    throw new RateLimitError(parseRetryAfterSeconds(response.headers?.get?.('Retry-After')));
  }

  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || `Request failed (${response.status})`);
  }

  const data = await response.json();
  return data.response;
};
