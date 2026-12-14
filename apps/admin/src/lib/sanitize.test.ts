import { describe, expect, it } from 'vitest';
import { escapeHtml, safeHttpUrl } from './sanitize';

describe('escapeHtml', () => {
  it('escapes HTML syntax and single/double quotes for attribute safety', () => {
    expect(escapeHtml(`" onclick="alert('x')&<>`)).toBe(
      '&quot; onclick=&quot;alert(&#39;x&#39;)&amp;&lt;&gt;'
    );
  });

  it('handles null and undefined cleanly', () => {
    expect(escapeHtml(null)).toBe('');
    expect(escapeHtml(undefined)).toBe('');
    expect(escapeHtml(42)).toBe('42');
  });
});

describe('safeHttpUrl', () => {
  it('accepts http and https URLs', () => {
    expect(safeHttpUrl('https://noticiencias.com/ciencia/test/')).toBe(
      'https://noticiencias.com/ciencia/test/'
    );
    expect(safeHttpUrl('  http://example.org/a?b=1  ')).toBe('http://example.org/a?b=1');
  });

  it('rejects javascript, data, empty, and non-URL strings', () => {
    expect(safeHttpUrl('javascript:alert(1)')).toBeNull();
    expect(safeHttpUrl('JAVASCRIPT:alert(1)')).toBeNull();
    expect(safeHttpUrl('data:text/html,<script>alert(1)</script>')).toBeNull();
    expect(safeHttpUrl('/relative/path')).toBeNull();
    expect(safeHttpUrl('')).toBeNull();
    expect(safeHttpUrl(null)).toBeNull();
  });
});
