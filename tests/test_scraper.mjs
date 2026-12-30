import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const scraper = require('../scraper/brightwheel-scraper.user.js');

test('sanitizeYear removes unsafe filename characters and falls back cleanly', () => {
    assert.equal(scraper.sanitizeYear(' 2026 '), '2026');
    assert.equal(scraper.sanitizeYear('2026/spring!'), '2026spring');
    assert.equal(scraper.sanitizeYear('   '), 'Unknown_Year');
});

test('normalizeMediaKey strips query strings and fragments for deduplication', () => {
    const a = 'https://cdn.example.com/media_images/123/img.jpg?Expires=111&Signature=AAA';
    const b = 'https://cdn.example.com/media_images/123/img.jpg?Expires=222&Signature=BBB#top';
    assert.equal(scraper.normalizeMediaKey(a), scraper.normalizeMediaKey(b));
    assert.equal(scraper.normalizeMediaKey(a), 'https://cdn.example.com/media_images/123/img.jpg');
});

test('isExcludedImageUrl filters avatars, logos, svgs, and inline/blob URIs', () => {
    assert.equal(scraper.isExcludedImageUrl(''), true);
    assert.equal(scraper.isExcludedImageUrl('data:image/png;base64,abc'), true);
    assert.equal(scraper.isExcludedImageUrl('blob:https://schools.mybrightwheel.com/123'), true);
    assert.equal(scraper.isExcludedImageUrl('https://cdn.example.com/icons/star.svg?v=1'), true);
    assert.equal(scraper.isExcludedImageUrl('https://cdn.example.com/avatar/user.jpg'), true);
    assert.equal(scraper.isExcludedImageUrl('https://cdn.example.com/brand/logo.png'), true);
    assert.equal(
        scraper.isExcludedImageUrl('https://cdn.example.com/media_images/99/photo.jpg?sig=xyz'),
        false
    );
});

test('parseDateText supports single-digit and zero-padded US dates and ISO dates', () => {
    assert.equal(scraper.parseDateText('03/05/2026'), '2026-03-05');
    assert.equal(scraper.parseDateText('Monday, 3/5/2026'), '2026-03-05');
    assert.equal(scraper.parseDateText('12/28/2026'), '2026-12-28');
    assert.equal(scraper.parseDateText('2026-4-9'), '2026-04-09');
    assert.equal(scraper.parseDateText(''), 'Unknown-Date');
});

test('parseTimeTo24h converts 12-hour clock times accurately', () => {
    assert.equal(scraper.parseTimeTo24h('12:00 AM'), '00:00');
    assert.equal(scraper.parseTimeTo24h('12:30 PM'), '12:30');
    assert.equal(scraper.parseTimeTo24h('1:05 PM'), '13:05');
    assert.equal(scraper.parseTimeTo24h('9:15 am'), '09:15');
    assert.equal(scraper.parseTimeTo24h('no time here'), '12:00');
});

test('extractMetadataFromText extracts time and isolates teacher captions', () => {
    const cardText = `
        Photo
        10:42 AM
        Leo was in a photo
        Link to full size image
        Building a huge block tower with friends!
        Like
        Comment
        Download
    `;
    const meta = scraper.extractMetadataFromText(cardText);
    assert.equal(meta.time, '10:42');
    assert.equal(meta.caption, 'Building a huge block tower with friends!');

    const videoCardText = `
        4:06 PM
        Show and tell!
        Play Video
    `;
    const videoMeta = scraper.extractMetadataFromText(videoCardText);
    assert.equal(videoMeta.time, '16:06');
    assert.equal(videoMeta.caption, 'Show and tell!');
});

test('buildManifest computes photo and video counts accurately', () => {
    const manifest = scraper.buildManifest('2026', [
        { type: 'photo', date: '2026-03-01', time: '09:00', caption: '', url: 'https://a' },
        { type: 'video', date: '2026-03-01', time: '09:05', caption: 'Hi', url: 'https://b' },
        { type: 'photo', date: '2026-03-02', time: '10:00', caption: '', url: 'https://c' }
    ]);
    assert.equal(manifest.schema_version, 2);
    assert.equal(manifest.mode, 'full');
    assert.equal(manifest.year, '2026');
    assert.deepEqual(manifest.counts, { photos: 2, videos: 1 });
    assert.equal(manifest.items.length, 3);

    const inc = scraper.buildManifest('since_2026-03-01', manifest.items, { sinceDate: '2026-03-01' });
    assert.equal(inc.mode, 'incremental');
    assert.equal(inc.since_date, '2026-03-01');
});

test('isBeforeCutoff keeps cutoff date inclusive and stops on strictly older dates', () => {
    assert.equal(scraper.isBeforeCutoff('2026-03-14', '2026-03-15'), true);
    assert.equal(scraper.isBeforeCutoff('2026-03-15', '2026-03-15'), false);
    assert.equal(scraper.isBeforeCutoff('2026-03-16', '2026-03-15'), false);
    assert.equal(scraper.isBeforeCutoff('Unknown-Date', '2026-03-15'), false);
    assert.equal(scraper.isBeforeCutoff('2026-03-10', null), false);
});

test('getNewestItemDate finds latest valid ISO date across items', () => {
    const newest = scraper.getNewestItemDate([
        { date: 'Unknown-Date' },
        { date: '2026-02-10' },
        { date: '2026-04-02' },
        { date: '2026-03-18' }
    ]);
    assert.equal(newest, '2026-04-02');
    assert.equal(scraper.getNewestItemDate([{ date: 'Unknown-Date' }]), null);
});
