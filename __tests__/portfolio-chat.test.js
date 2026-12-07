'use strict';

/* global document */
import { jest } from '@jest/globals';
import {
  RATE_LIMIT_CONFIG,
  getRemainingRequests,
  isRateLimited,
  recordRequest,
  RateLimitError,
  renderAssistantMarkdown,
  sendMessage,
} from '../src/lib/chat.js';

/** Minimal in-memory Storage stand-in. */
const makeStorage = () => {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
  };
};

describe('rate limiting', () => {
  test('starts with the full quota and decrements per request', () => {
    const storage = makeStorage();
    expect(getRemainingRequests(storage)).toBe(RATE_LIMIT_CONFIG.MAX_REQUESTS);
    recordRequest(storage);
    expect(getRemainingRequests(storage)).toBe(RATE_LIMIT_CONFIG.MAX_REQUESTS - 1);
    expect(isRateLimited(storage)).toBe(false);
  });

  test('blocks once the quota is exhausted', () => {
    const storage = makeStorage();
    for (let i = 0; i < RATE_LIMIT_CONFIG.MAX_REQUESTS; i += 1) recordRequest(storage);
    expect(getRemainingRequests(storage)).toBe(0);
    expect(isRateLimited(storage)).toBe(true);
  });

  test('ignores timestamps older than the window', () => {
    const storage = makeStorage();
    const stale = Date.now() - RATE_LIMIT_CONFIG.WINDOW_MS - 1000;
    storage.setItem(RATE_LIMIT_CONFIG.STORAGE_KEY, JSON.stringify([stale, stale]));
    expect(getRemainingRequests(storage)).toBe(RATE_LIMIT_CONFIG.MAX_REQUESTS);
  });
});

describe('renderAssistantMarkdown', () => {
  test('escapes HTML then applies bold/italic', () => {
    expect(renderAssistantMarkdown('a <b> **x** *y*')).toBe(
      'a &lt;b&gt; <strong>x</strong> <em>y</em>'
    );
  });

  test('links markdown and bare URLs, and converts newlines', () => {
    expect(renderAssistantMarkdown('[site](https://x.com)')).toContain(
      '<a href="https://x.com" target="_blank" rel="noopener noreferrer">site</a>'
    );
    expect(renderAssistantMarkdown('line1\nline2')).toBe('line1<br>line2');
  });
});

/** Renders text and parses it into a DOM container for attribute-level checks. */
const renderToDom = (text) => {
  const container = document.createElement('div');
  container.innerHTML = renderAssistantMarkdown(text);
  return container;
};

const EVENT_ATTRIBUTES = /^on/i;

/** Asserts no anchor or element carries a script scheme or an event handler. */
const expectNoScriptVectors = (container) => {
  container.querySelectorAll('*').forEach((el) => {
    [...el.attributes].forEach((attr) => {
      expect(attr.name).not.toMatch(EVENT_ATTRIBUTES);
    });
  });
  container.querySelectorAll('a').forEach((a) => {
    expect(a.getAttribute('href')).toMatch(/^(https?:\/\/|mailto:)/i);
    expect([...a.attributes].map((attr) => attr.name).sort()).toEqual(['href', 'rel', 'target']);
  });
};

describe('renderAssistantMarkdown safety', () => {
  test('does not link a javascript: target and keeps the text', () => {
    const dom = renderToDom('[x](javascript:alert(1))');
    expect(dom.querySelectorAll('a')).toHaveLength(0);
    expect(dom.textContent).toContain('x');
    expect(renderAssistantMarkdown('[x](javascript:alert(1))')).not.toMatch(/href/i);
  });

  test('a quote in a link target cannot break out of the attribute', () => {
    const out = '[x](https://a.example" onmouseover="alert(1))';
    const dom = renderToDom(out);
    expectNoScriptVectors(dom);
    expect(renderAssistantMarkdown(out)).not.toMatch(/onmouseover=/i);
    expect(renderAssistantMarkdown(out)).not.toContain('"alert');
  });

  test('a quote inside an otherwise valid target stays inside the href', () => {
    const dom = renderToDom('[x](https://a.example/?q="1"&r=\'2\')');
    const anchors = dom.querySelectorAll('a');
    expect(anchors).toHaveLength(1);
    expect(anchors[0].getAttribute('href')).toBe('https://a.example/?q="1"&r=\'2\'');
    expectNoScriptVectors(dom);
  });

  test.each([
    ['data:text/html,<script>alert(1)</script>'],
    ['vbscript:msgbox(1)'],
    ['JaVaScRiPt:alert(1)'],
    ['  javascript:alert(1)'],
    ['java\tscript:alert(1)'],
    ['//evil.example/x'],
    ['/relative'],
  ])('does not link target %s', (target) => {
    const dom = renderToDom(`[x](${target})`);
    expect(dom.querySelectorAll('a')).toHaveLength(0);
    expectNoScriptVectors(dom);
  });

  test('rejects targets containing whitespace or control characters', () => {
    expect(renderToDom('[x](https://a.example/a b)').querySelectorAll('a')).toHaveLength(0);
    expect(renderToDom('[x](https://a.example/a\u0007b)').querySelectorAll('a')).toHaveLength(0);
  });

  test('escapes quotes in text outside any link', () => {
    const out = renderAssistantMarkdown('say "hi" & \'bye\'');
    expect(out).toBe('say &quot;hi&quot; &amp; &#39;bye&#39;');
  });

  test('links a normal https markdown link with hardened attributes', () => {
    const a = renderToDom('[site](https://x.com/path?a=1&b=2)').querySelector('a');
    expect(a.getAttribute('href')).toBe('https://x.com/path?a=1&b=2');
    expect(a.getAttribute('target')).toBe('_blank');
    expect(a.getAttribute('rel')).toBe('noopener noreferrer');
    expect(a.textContent).toBe('site');
  });

  test('links http and mixed-case schemes', () => {
    expect(renderToDom('[s](http://x.com)').querySelector('a').getAttribute('href')).toBe(
      'http://x.com'
    );
    expect(renderToDom('[s](HTTPS://x.com)').querySelector('a')).not.toBeNull();
  });

  test('links a mailto target', () => {
    const a = renderToDom('[mail me](mailto:hi@example.com)').querySelector('a');
    expect(a.getAttribute('href')).toBe('mailto:hi@example.com');
    expect(a.getAttribute('rel')).toBe('noopener noreferrer');
  });

  test('autolinks a bare https URL', () => {
    const a = renderToDom('see https://example.com/page now').querySelector('a');
    expect(a.getAttribute('href')).toBe('https://example.com/page');
    expect(a.getAttribute('rel')).toBe('noopener noreferrer');
  });

  test('does not autolink a bare mailto or javascript target', () => {
    expect(renderToDom('mailto:hi@example.com').querySelectorAll('a')).toHaveLength(0);
    expect(renderToDom('javascript:alert(1)').querySelectorAll('a')).toHaveLength(0);
  });

  test('a markdown link followed by a bare URL yields exactly two anchors', () => {
    const dom = renderToDom('[site](https://a.example) and https://b.example');
    const anchors = [...dom.querySelectorAll('a')];
    expect(anchors.map((a) => a.getAttribute('href'))).toEqual([
      'https://a.example',
      'https://b.example',
    ]);
    expect(anchors[0].textContent).toBe('site');
    expect(dom.querySelectorAll('a a')).toHaveLength(0);
  });

  test('link text that is itself a URL is not double-linked', () => {
    const dom = renderToDom('[https://a.example](https://a.example)');
    expect(dom.querySelectorAll('a')).toHaveLength(1);
    expect(dom.querySelectorAll('a a')).toHaveLength(0);
  });

  test('bold, italic and line breaks still work around links', () => {
    expect(renderAssistantMarkdown('**b**\n*i*')).toBe('<strong>b</strong><br><em>i</em>');
  });
});

describe('sendMessage', () => {
  test('posts the conversation and returns the response text', async () => {
    const fetchFn = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ response: 'hi there' }),
    });
    const out = await sendMessage([{ role: 'user', content: 'hi' }], {
      apiUrl: 'https://api.test/',
      fetchFn,
    });
    expect(out).toBe('hi there');
    expect(fetchFn).toHaveBeenCalledWith(
      'https://api.test/',
      expect.objectContaining({ method: 'POST' })
    );
  });

  test('throws on a non-OK status', async () => {
    const fetchFn = jest.fn().mockResolvedValue({
      ok: false,
      status: 500,
      json: async () => ({ error: 'boom' }),
    });
    await expect(sendMessage([], { apiUrl: 'https://api.test/', fetchFn })).rejects.toThrow('boom');
  });

  test('throws RateLimitError with parsed Retry-After seconds on 429', async () => {
    const fetchFn = jest.fn().mockResolvedValue({
      ok: false,
      status: 429,
      headers: { get: (name) => (name.toLowerCase() === 'retry-after' ? '120' : null) },
      json: async () => ({ error: 'Too many requests. Please try again later.' }),
    });
    const error = await sendMessage([], { apiUrl: 'https://api.test/', fetchFn }).catch((e) => e);
    expect(error).toBeInstanceOf(RateLimitError);
    expect(error).toBeInstanceOf(Error);
    expect(error.retryAfterSeconds).toBe(120);
  });

  test('RateLimitError carries null when Retry-After is absent or unparseable', async () => {
    const make = (value) =>
      jest.fn().mockResolvedValue({
        ok: false,
        status: 429,
        headers: { get: () => value },
        json: async () => ({ error: 'Too many requests. Please try again later.' }),
      });
    const absent = await sendMessage([], { fetchFn: make(null) }).catch((e) => e);
    const junk = await sendMessage([], { fetchFn: make('soon') }).catch((e) => e);
    expect(absent).toBeInstanceOf(RateLimitError);
    expect(absent.retryAfterSeconds).toBeNull();
    expect(junk).toBeInstanceOf(RateLimitError);
    expect(junk.retryAfterSeconds).toBeNull();
  });

  test('a 429 without a headers object still throws RateLimitError', async () => {
    const fetchFn = jest.fn().mockResolvedValue({ ok: false, status: 429, json: async () => ({}) });
    const error = await sendMessage([], { fetchFn }).catch((e) => e);
    expect(error).toBeInstanceOf(RateLimitError);
    expect(error.retryAfterSeconds).toBeNull();
  });

  test('a 500 still throws a plain Error, not RateLimitError', async () => {
    const fetchFn = jest.fn().mockResolvedValue({
      ok: false,
      status: 500,
      headers: { get: () => null },
      json: async () => ({ error: 'boom' }),
    });
    const error = await sendMessage([], { fetchFn }).catch((e) => e);
    expect(error).toBeInstanceOf(Error);
    expect(error).not.toBeInstanceOf(RateLimitError);
    expect(error.message).toBe('boom');
  });
});
