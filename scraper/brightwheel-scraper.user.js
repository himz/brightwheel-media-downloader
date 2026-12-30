// ==UserScript==
// @name         Brightwheel Media Manifest Exporter
// @namespace    https://github.com/himz/brightwheel-media-downloader
// @version      4.1
// @description  Exports Brightwheel photo/video URLs, dates, times, and teacher captions to a JSON manifest (supports yearly & incremental backups)
// @match        https://schools.mybrightwheel.com/*
// @grant        none
// ==/UserScript==

(function () {
    'use strict';

    const BUTTON_ID = 'bw-media-manifest-exporter-btn';
    const PANEL_ID = 'bw-media-manifest-exporter-panel';
    const STORAGE_PREFIX = 'bw_exporter_last_date:';
    const SCROLL_INTERVAL_MS = 2000;
    const MAX_IDLE_TICKS = 10;
    const MIN_IMAGE_DIMENSION_PX = 64;
    const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

    const BOILERPLATE_PATTERNS = [
        /^\d{1,2}:\d{2}\s*[AP]M$/i,
        /^(photo|video|daily report|download|share|like|comment|view|load more|play video|pause|mute|unmute|fullscreen)$/i,
        /was in a (photo|video)/i,
        /^link to full size image/i
    ];

    function sanitizeYear(raw) {
        return String(raw || '').trim().replace(/[^a-zA-Z0-9_-]/g, '') || 'Unknown_Year';
    }

    function normalizeMediaKey(url) {
        if (!url) return '';
        return url.split('?')[0].split('#')[0];
    }

    function isExcludedImageUrl(url) {
        if (!url) return true;
        const lower = url.toLowerCase();
        if (lower.startsWith('data:') || lower.startsWith('blob:')) return true;
        const pathOnly = normalizeMediaKey(lower);
        if (pathOnly.endsWith('.svg')) return true;
        if (lower.includes('avatar') || lower.includes('logo')) return true;
        return false;
    }

    function parseDateText(rawText) {
        const text = String(rawText || '').trim();
        if (!text) return 'Unknown-Date';

        const usMatch = text.match(/(\d{1,2})\/(\d{1,2})\/(\d{4})/);
        if (usMatch) {
            const month = usMatch[1].padStart(2, '0');
            const day = usMatch[2].padStart(2, '0');
            return `${usMatch[3]}-${month}-${day}`;
        }

        const isoMatch = text.match(/(\d{4})-(\d{1,2})-(\d{1,2})/);
        if (isoMatch) {
            const month = isoMatch[2].padStart(2, '0');
            const day = isoMatch[3].padStart(2, '0');
            return `${isoMatch[1]}-${month}-${day}`;
        }

        return text.replace(/[^a-zA-Z0-9_-]/g, '') || 'Unknown-Date';
    }

    function parseTimeTo24h(text) {
        const match = String(text || '').match(/\b(\d{1,2}):(\d{2})\s*([AP]M)\b/i);
        if (!match) return '12:00';
        let hours = parseInt(match[1], 10);
        const minutes = match[2];
        const meridiem = match[3].toUpperCase();
        if (meridiem === 'PM' && hours !== 12) hours += 12;
        if (meridiem === 'AM' && hours === 12) hours = 0;
        return `${String(hours).padStart(2, '0')}:${minutes}`;
    }

    function isBeforeCutoff(itemDate, sinceDate) {
        if (!sinceDate || !ISO_DATE_RE.test(sinceDate)) return false;
        if (!itemDate || !ISO_DATE_RE.test(itemDate)) return false;
        return itemDate < sinceDate;
    }

    function getNewestItemDate(items) {
        let newest = null;
        for (const item of items) {
            if (item && ISO_DATE_RE.test(item.date)) {
                if (!newest || item.date > newest) {
                    newest = item.date;
                }
            }
        }
        return newest;
    }

    function formatTodayIso(now = new Date()) {
        const y = now.getFullYear();
        const m = String(now.getMonth() + 1).padStart(2, '0');
        const d = String(now.getDate()).padStart(2, '0');
        return `${y}-${m}-${d}`;
    }

    function extractMetadataFromText(cardText) {
        const lines = String(cardText || '')
            .split('\n')
            .map(line => line.trim())
            .filter(Boolean);

        const timeLine = lines.find(line => /\b\d{1,2}:\d{2}\s*[AP]M\b/i.test(line));
        const time = timeLine ? parseTimeTo24h(timeLine) : '12:00';

        const captionLines = lines.filter(
            line => !BOILERPLATE_PATTERNS.some(rx => rx.test(line))
        );

        return {
            time,
            caption: captionLines.join(' ').trim()
        };
    }

    function getClosestDate(el, rootDoc = document) {
        const dateLabels = Array.from(rootDoc.querySelectorAll('[class*="dayLabel"]'));
        const preceding = dateLabels.filter(label =>
            label.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING
        );

        if (preceding.length > 0) {
            const closest = preceding[preceding.length - 1];
            const rawText =
                closest.childNodes[0]?.textContent?.trim() ||
                closest.textContent?.trim() ||
                '';
            return parseDateText(rawText);
        }
        return 'Unknown-Date';
    }

    function hasReachedOlderDate(sinceDate, rootDoc = document) {
        if (!sinceDate || !ISO_DATE_RE.test(sinceDate)) return false;
        const dateLabels = Array.from(rootDoc.querySelectorAll('[class*="dayLabel"]'));
        for (const label of dateLabels) {
            const rawText =
                label.childNodes[0]?.textContent?.trim() ||
                label.textContent?.trim() ||
                '';
            const parsed = parseDateText(rawText);
            if (isBeforeCutoff(parsed, sinceDate)) {
                return true;
            }
        }
        return false;
    }

    function extractCardMetadata(el) {
        // Walk up to the enclosing activity card container
        const card =
            el.closest('[class*="activity-card-module-card"], [class*="activityCard"], article') ||
            el.parentElement?.parentElement?.parentElement;

        if (!card) return { time: '12:00', caption: '' };
        return extractMetadataFromText(card.innerText || card.textContent || '');
    }

    function collectVisibleMedia(mediaMap, sinceDate = null, rootDoc = document) {
        // 1. High-resolution photos
        rootDoc.querySelectorAll('img').forEach(img => {
            if (isExcludedImageUrl(img.src)) return;

            const parentLink = img.closest('a');
            const hasFullResLink = Boolean(
                parentLink?.href && parentLink.href.includes('media_images')
            );

            // Skip tiny UI icons unless wrapped in a Brightwheel media link
            if (
                !hasFullResLink &&
                img.naturalWidth > 0 &&
                img.naturalHeight > 0 &&
                img.naturalWidth < MIN_IMAGE_DIMENSION_PX &&
                img.naturalHeight < MIN_IMAGE_DIMENSION_PX
            ) {
                return;
            }

            const finalUrl = hasFullResLink ? parentLink.href : img.src;
            if (isExcludedImageUrl(finalUrl)) return;

            const key = normalizeMediaKey(finalUrl);
            if (!mediaMap.has(key)) {
                const date = getClosestDate(img, rootDoc);
                if (isBeforeCutoff(date, sinceDate)) return;

                const { time, caption } = extractCardMetadata(img);
                mediaMap.set(key, {
                    type: 'photo',
                    date,
                    time,
                    caption,
                    url: finalUrl
                });
            }
        });

        // 2. HLS video streams
        rootDoc.querySelectorAll('video').forEach(vid => {
            const sourceTag = vid.querySelector('source[src]');
            const src = sourceTag ? sourceTag.src : (vid.src || vid.currentSrc);
            if (!src || src.startsWith('blob:')) return;

            const key = normalizeMediaKey(src);
            if (!mediaMap.has(key)) {
                const date = getClosestDate(vid, rootDoc);
                if (isBeforeCutoff(date, sinceDate)) return;

                const { time, caption } = extractCardMetadata(vid);
                mediaMap.set(key, {
                    type: 'video',
                    date,
                    time,
                    caption,
                    url: src
                });
            }
        });
    }

    function buildManifest(year, items, options = {}) {
        const photoCount = items.filter(i => i.type === 'photo').length;
        const videoCount = items.filter(i => i.type === 'video').length;
        const manifest = {
            schema_version: 2,
            year,
            mode: options.sinceDate ? 'incremental' : 'full',
            exported_at: new Date().toISOString(),
            counts: { photos: photoCount, videos: videoCount },
            items
        };
        if (options.sinceDate) {
            manifest.since_date = options.sinceDate;
        }
        return manifest;
    }

    function findLoadMoreButton(rootDoc = document) {
        return Array.from(rootDoc.querySelectorAll('button')).find(
            btn =>
                !btn.disabled &&
                btn.id !== BUTTON_ID &&
                !btn.closest(`#${PANEL_ID}`) &&
                btn.innerText &&
                btn.innerText.toLowerCase().includes('load more')
        );
    }

    function getFeedStorageKey() {
        const path = (typeof window !== 'undefined' && window.location?.pathname) || 'default';
        return `${STORAGE_PREFIX}${path}`;
    }

    function loadLastExportDate() {
        try {
            return (
                window.localStorage.getItem(getFeedStorageKey()) ||
                window.localStorage.getItem(`${STORAGE_PREFIX}latest`) ||
                ''
            );
        } catch {
            return '';
        }
    }

    function saveLastExportDate(isoDate) {
        if (!isoDate || !ISO_DATE_RE.test(isoDate)) return;
        try {
            window.localStorage.setItem(getFeedStorageKey(), isoDate);
            window.localStorage.setItem(`${STORAGE_PREFIX}latest`, isoDate);
        } catch {
            // Ignore storage quota / privacy-mode errors
        }
    }

    function initBrowserUI() {
        if (typeof document === 'undefined' || !document.body) return;
        if (document.getElementById(BUTTON_ID)) return;

        const btn = document.createElement('button');
        btn.id = BUTTON_ID;
        btn.type = 'button';
        btn.innerText = '⬇️ Export Media Manifest';
        Object.assign(btn.style, {
            position: 'fixed',
            bottom: '20px',
            right: '20px',
            zIndex: '10000',
            padding: '12px 20px',
            backgroundColor: '#1DA1F2',
            color: '#fff',
            border: 'none',
            borderRadius: '8px',
            fontWeight: 'bold',
            fontSize: '14px',
            cursor: 'pointer',
            boxShadow: '0 4px 10px rgba(0,0,0,0.18)'
        });

        const panel = document.createElement('div');
        panel.id = PANEL_ID;
        Object.assign(panel.style, {
            position: 'fixed',
            bottom: '72px',
            right: '20px',
            zIndex: '10000',
            width: '290px',
            padding: '14px 16px',
            backgroundColor: '#ffffff',
            color: '#1f2937',
            border: '1px solid #e5e7eb',
            borderRadius: '10px',
            boxShadow: '0 10px 25px rgba(0,0,0,0.18)',
            fontFamily: 'system-ui, -apple-system, sans-serif',
            fontSize: '13px',
            display: 'none'
        });

        const currentYear = String(new Date().getFullYear());
        panel.innerHTML = `
            <div style="font-weight:700;font-size:14px;margin-bottom:10px;">Brightwheel Media Export</div>
            <label style="display:flex;align-items:center;gap:6px;margin-bottom:6px;cursor:pointer;">
                <input type="radio" name="bw-export-mode" value="full" checked />
                <span><strong>Full / Yearly Feed</strong></span>
            </label>
            <div id="bw-full-opts" style="margin:0 0 10px 22px;">
                <label style="display:block;font-size:12px;color:#4b5563;margin-bottom:3px;">Batch label / year</label>
                <input id="bw-year-input" type="text" value="${currentYear}" style="width:100%;box-sizing:border-box;padding:6px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;" />
            </div>
            <label style="display:flex;align-items:center;gap:6px;margin-bottom:6px;cursor:pointer;">
                <input type="radio" name="bw-export-mode" value="since" />
                <span><strong>Since Date</strong> (regular backup)</span>
            </label>
            <div id="bw-since-opts" style="margin:0 0 12px 22px;display:none;">
                <label style="display:block;font-size:12px;color:#4b5563;margin-bottom:3px;">Stop once feed passes date</label>
                <input id="bw-since-input" type="date" style="width:100%;box-sizing:border-box;padding:6px 8px;border:1px solid #d1d5db;border-radius:6px;font-size:13px;" />
                <div id="bw-last-hint" style="font-size:11px;color:#6b7280;margin-top:4px;"></div>
            </div>
            <div style="display:flex;gap:8px;justify-content:flex-end;">
                <button id="bw-cancel-btn" type="button" style="padding:7px 12px;background:#f3f4f6;color:#374151;border:none;border-radius:6px;cursor:pointer;font-weight:600;">Cancel</button>
                <button id="bw-start-btn" type="button" style="padding:7px 14px;background:#1DA1F2;color:#fff;border:none;border-radius:6px;cursor:pointer;font-weight:600;">Start Export</button>
            </div>
        `;

        document.body.appendChild(panel);
        document.body.appendChild(btn);

        const modeRadios = panel.querySelectorAll('input[name="bw-export-mode"]');
        const fullOpts = panel.querySelector('#bw-full-opts');
        const sinceOpts = panel.querySelector('#bw-since-opts');
        const yearInput = panel.querySelector('#bw-year-input');
        const sinceInput = panel.querySelector('#bw-since-input');
        const lastHint = panel.querySelector('#bw-last-hint');
        const cancelBtn = panel.querySelector('#bw-cancel-btn');
        const startBtn = panel.querySelector('#bw-start-btn');

        function syncModeUI() {
            const mode = panel.querySelector('input[name="bw-export-mode"]:checked')?.value || 'full';
            fullOpts.style.display = mode === 'full' ? 'block' : 'none';
            sinceOpts.style.display = mode === 'since' ? 'block' : 'none';
        }

        modeRadios.forEach(radio => radio.addEventListener('change', syncModeUI));

        let scrollInterval = null;
        let activeMediaMap = null;
        let activeLabel = null;
        let activeSinceDate = null;

        function resetButton() {
            btn.innerText = '⬇️ Export Media Manifest';
            btn.style.backgroundColor = '#1DA1F2';
        }

        function formatRunningLabel(mediaMap) {
            let photos = 0;
            let videos = 0;
            mediaMap.forEach(item => {
                if (item.type === 'photo') photos++;
                else if (item.type === 'video') videos++;
            });
            return `⏹️ Stop & Export (${photos} photos, ${videos} videos)`;
        }

        function finishAndExport() {
            if (scrollInterval) {
                clearInterval(scrollInterval);
                scrollInterval = null;
            }

            const items = Array.from(activeMediaMap.values());
            if (items.length === 0) {
                const msg = activeSinceDate
                    ? `No photos or videos found on or after ${activeSinceDate}.`
                    : 'No photos or videos found on this feed. Make sure you are on your child\'s activity feed.';
                alert(msg);
                resetButton();
                return;
            }

            const newestDate = getNewestItemDate(items);
            if (newestDate) {
                saveLastExportDate(newestDate);
            }

            const manifest = buildManifest(activeLabel, items, { sinceDate: activeSinceDate });
            const blob = new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `brightwheel_manifest_${activeLabel}.json`;
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(url), 5000);

            btn.style.backgroundColor = '#17BF63';
            btn.innerText = `✅ Exported ${manifest.counts.photos} photos, ${manifest.counts.videos} videos`;
            setTimeout(resetButton, 5000);
        }

        function openPanel() {
            const savedDate = loadLastExportDate();
            if (savedDate && ISO_DATE_RE.test(savedDate)) {
                sinceInput.value = savedDate;
                lastHint.textContent = `Last export reached ${savedDate}`;
            } else {
                const thirtyDaysAgo = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000);
                sinceInput.value = formatTodayIso(thirtyDaysAgo);
                lastHint.textContent = 'Defaulted to 30 days ago';
            }
            syncModeUI();
            panel.style.display = 'block';
        }

        cancelBtn.addEventListener('click', () => {
            panel.style.display = 'none';
        });

        startBtn.addEventListener('click', () => {
            const mode = panel.querySelector('input[name="bw-export-mode"]:checked')?.value || 'full';
            if (mode === 'since') {
                const chosenDate = (sinceInput.value || '').trim();
                if (!ISO_DATE_RE.test(chosenDate)) {
                    alert('Please choose a valid start date (YYYY-MM-DD).');
                    return;
                }
                activeSinceDate = chosenDate;
                activeLabel = `since_${chosenDate}_to_${formatTodayIso()}`;
            } else {
                activeSinceDate = null;
                activeLabel = sanitizeYear(yearInput.value);
            }

            panel.style.display = 'none';
            activeMediaMap = new Map();
            let lastHeight = 0;
            let lastCount = 0;
            let idleTicks = 0;

            btn.style.backgroundColor = '#E0245E';
            btn.innerText = '⏹️ Stop & Export (0 photos, 0 videos)';

            scrollInterval = setInterval(() => {
                collectVisibleMedia(activeMediaMap, activeSinceDate);
                btn.innerText = formatRunningLabel(activeMediaMap);

                if (activeSinceDate && hasReachedOlderDate(activeSinceDate)) {
                    finishAndExport();
                    return;
                }

                const loadMoreBtn = findLoadMoreButton();
                if (loadMoreBtn) {
                    loadMoreBtn.click();
                }

                window.scrollTo(0, document.body.scrollHeight);

                const currentHeight = document.body.scrollHeight;
                const currentCount = activeMediaMap.size;
                const madeProgress =
                    Boolean(loadMoreBtn) ||
                    currentHeight !== lastHeight ||
                    currentCount !== lastCount;

                if (madeProgress) {
                    lastHeight = currentHeight;
                    lastCount = currentCount;
                    idleTicks = 0;
                } else {
                    idleTicks++;
                    if (idleTicks >= MAX_IDLE_TICKS) {
                        finishAndExport();
                    }
                }
            }, SCROLL_INTERVAL_MS);
        });

        btn.addEventListener('click', () => {
            if (scrollInterval) {
                finishAndExport();
                return;
            }
            if (panel.style.display === 'block') {
                panel.style.display = 'none';
            } else {
                openPanel();
            }
        });
    }

    initBrowserUI();

    // Export pure helpers for Node-based unit tests without affecting browser execution
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = {
            sanitizeYear,
            normalizeMediaKey,
            isExcludedImageUrl,
            parseDateText,
            parseTimeTo24h,
            isBeforeCutoff,
            getNewestItemDate,
            extractMetadataFromText,
            buildManifest
        };
    }
})();
