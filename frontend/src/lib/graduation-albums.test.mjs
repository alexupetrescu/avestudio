import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ALBUM_COVERS, ALBUM_SIZES, albumQuote } from './graduation-albums.ts';

const expected = {
  '20x20': [[180, 15], [200, 15], [250, 18]],
  '30x20': [[230, 18], [240, 18], [290, 18]],
  '30x30': [[290, 25], [320, 25], [350, 25]],
};

test('all nine album prices include the minimum twenty pages', () => {
  for (const size of ALBUM_SIZES) for (const [index, cover] of ALBUM_COVERS.entries()) {
    const quote = albumQuote(size.id, cover.id, 20);
    assert.equal(quote.total, expected[size.id][index][0], `${size.id}/${cover.id}`);
    assert.equal(quote.sheets, 10);
    assert.equal(quote.extra, 0);
  }
});

test('each additional pair of pages uses the correct size and cover rate', () => {
  for (const size of ALBUM_SIZES) for (const [index, cover] of ALBUM_COVERS.entries()) {
    const [base, pair] = expected[size.id][index];
    assert.equal(albumQuote(size.id, cover.id, 22).total, base + pair);
    const quote = albumQuote(size.id, cover.id, 32);
    assert.equal(quote.total, base + 6 * pair);
    assert.equal(quote.extraPairs, 6);
    assert.equal(quote.sheets, 16);
  }
});

test('page counts below twenty, odd, fractional, or unsafe never produce a quote', () => {
  for (const pages of [0, 18, 19, 21, 23, 20.5, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1]) {
    assert.equal(albumQuote('20x20', 'printed', pages), null);
  }
});
