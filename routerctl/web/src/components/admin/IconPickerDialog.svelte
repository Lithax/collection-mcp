<script>
  // Subtle icon picker dialog for identities, connections, connection groups, and profiles.
  // Supports Auto (default pattern matcher), built-in presets (providers + general), short emoji/text glyph,
  // and client-resized raster image upload (PNG/JPEG/WebP/GIF only; no SVG, capped for auth.json + CSP).
  import { untrack } from 'svelte';
  import RotateCcw from '@lucide/svelte/icons/rotate-ccw';
  import Save from '@lucide/svelte/icons/save';
  import Upload from '@lucide/svelte/icons/upload';
  import * as Dialog from '$lib/components/ui/dialog/index.js';
  import AvatarIcon from './AvatarIcon.svelte';
  import Result from '../Result.svelte';
  import {
    GENERAL_PRESETS,
    ICON_DATA_URL_MAX,
    PROVIDER_PRESETS,
    resolveIcon,
    validateGlyph,
    validateIconDataUrl,
  } from '../../lib/icons.js';

  let {
    open = $bindable(false),
    title = 'Choose icon',
    description = '',
    kind = 'connection',
    name = '',
    context = {},
    currentIcon = '',
    onsave = async (_icon) => ({ ok: true }),
  } = $props();

  let selected = $state(''); // '' = auto, 'preset:<id>', 'glyph:<text>', 'data:image/...'
  let glyphInput = $state('');
  let imageError = $state('');
  let error = $state('');
  let result = $state(null);
  let saving = $state(false);
  let fileInput = $state(null);

  const autoResolved = $derived(resolveIcon('', kind, name, context));
  const previewResolved = $derived(resolveIcon(selected, kind, name, context));

  $effect(() => {
    if (!open) return;
    untrack(() => {
      selected = currentIcon || '';
      glyphInput = selected.startsWith('glyph:') ? selected.slice(6) : '';
      imageError = '';
      error = '';
      result = null;
    });
  });

  function chooseAuto() {
    selected = '';
    error = '';
    imageError = '';
  }

  function choosePreset(id) {
    selected = `preset:${id}`;
    error = '';
    imageError = '';
  }

  function applyGlyph() {
    const trimmed = glyphInput.trim();
    if (!trimmed) {
      chooseAuto();
      return;
    }
    const problem = validateGlyph(trimmed);
    if (problem) {
      error = problem;
      return;
    }
    selected = `glyph:${trimmed}`;
    error = '';
    imageError = '';
  }

  async function handleFile(event) {
    const file = event.currentTarget?.files?.[0];
    if (event.currentTarget) event.currentTarget.value = '';
    imageError = '';
    error = '';
    if (!file) return;
    const allowed = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'];
    if (!allowed.includes(file.type)) {
      imageError = 'Choose a PNG, JPEG, WebP, or GIF image (SVG is not allowed).';
      return;
    }
    try {
      const dataUrl = await resizeToDataUrl(file, 96);
      const problem = validateIconDataUrl(dataUrl);
      if (problem) {
        imageError = problem;
        return;
      }
      selected = dataUrl;
    } catch {
      imageError = 'Could not read that image file.';
    }
  }

  function resizeToDataUrl(file, maxSide) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('read failed'));
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => reject(new Error('decode failed'));
        img.onload = () => {
          const canvas = document.createElement('canvas');
          canvas.width = maxSide;
          canvas.height = maxSide;
          const ctx = canvas.getContext('2d');
          if (!ctx) {
            reject(new Error('canvas unavailable'));
            return;
          }
          // Center-crop to square for crisp avatar framing.
          const side = Math.min(img.width, img.height);
          const sx = Math.max(0, (img.width - side) / 2);
          const sy = Math.max(0, (img.height - side) / 2);
          ctx.clearRect(0, 0, maxSide, maxSide);
          ctx.drawImage(img, sx, sy, side, side, 0, 0, maxSide, maxSide);
          let out = canvas.toDataURL('image/webp', 0.86);
          if (!out.startsWith('data:image/webp') || out.length > ICON_DATA_URL_MAX) {
            out = canvas.toDataURL('image/png');
          }
          if (out.length > ICON_DATA_URL_MAX) {
            out = canvas.toDataURL('image/jpeg', 0.82);
          }
          resolve(out);
        };
        img.src = String(reader.result);
      };
      reader.readAsDataURL(file);
    });
  }

  async function save(event) {
    event?.preventDefault();
    error = '';
    result = null;
    if (selected.startsWith('glyph:')) {
      const problem = validateGlyph(selected.slice(6));
      if (problem) {
        error = problem;
        return;
      }
    } else if (selected.startsWith('data:')) {
      const problem = validateIconDataUrl(selected);
      if (problem) {
        imageError = problem;
        return;
      }
    }
    saving = true;
    const r = await onsave(selected);
    saving = false;
    if (r?.ok !== false) {
      open = false;
    } else {
      result = r;
    }
  }
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="flex max-h-[88vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-xl">
    <Dialog.Header class="border-b px-5 py-4">
      <div class="flex items-center gap-3">
        <AvatarIcon icon={selected} {kind} {name} {context} size="lg" />
        <div class="min-w-0">
          <Dialog.Title class="truncate">{title}</Dialog.Title>
          <Dialog.Description class="mt-0.5">
            {#if description}
              {description}
            {:else if !selected}
              Using automatic match: {autoResolved.matchedLabel}.
            {:else}
              Custom icon ({previewResolved.matchedLabel}). Clear to return to auto-match.
            {/if}
          </Dialog.Description>
        </div>
      </div>
    </Dialog.Header>

    <div class="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <button
          type="button"
          class="btn h-8 {!selected ? 'btn-primary' : ''}"
          aria-pressed={!selected}
          onclick={chooseAuto}
        >
          <RotateCcw size={14} /> Auto ({autoResolved.matchedLabel})
        </button>
        <input
          bind:this={fileInput}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/gif"
          class="hidden"
          onchange={handleFile}
        />
        <button type="button" class="btn h-8" onclick={() => fileInput?.click()}>
          <Upload size={14} /> Upload image
        </button>
      </div>
      {#if imageError}<p class="text-xs text-red-700 dark:text-red-300" role="alert">{imageError}</p>{/if}

      <div class="space-y-2">
        <span class="label mb-0">Providers</span>
        <div class="grid grid-cols-4 gap-2 sm:grid-cols-8">
          {#each PROVIDER_PRESETS as p (p.id)}
            <button
              type="button"
              class="flex flex-col items-center gap-1 rounded-lg border px-1 py-2 text-center transition-colors hover:bg-muted {selected === `preset:${p.id}` ? 'border-primary bg-primary/8 ring-1 ring-primary/40' : 'border-border'}"
              aria-pressed={selected === `preset:${p.id}`}
              title="{p.label} — {p.hint}"
              onclick={() => choosePreset(p.id)}
            >
              <AvatarIcon icon={`preset:${p.id}`} kind="connection" name={p.label} size="md" />
              <span class="w-full truncate text-[11px] font-medium">{p.label}</span>
            </button>
          {/each}
        </div>
      </div>

      <div class="space-y-2">
        <span class="label mb-0">General</span>
        <div class="grid grid-cols-4 gap-2 sm:grid-cols-8">
          {#each GENERAL_PRESETS as p (p.id)}
            <button
              type="button"
              class="flex flex-col items-center gap-1 rounded-lg border px-1 py-2 text-center transition-colors hover:bg-muted {selected === `preset:${p.id}` ? 'border-primary bg-primary/8 ring-1 ring-primary/40' : 'border-border'}"
              aria-pressed={selected === `preset:${p.id}`}
              aria-label={p.label}
              title={p.label}
              onclick={() => choosePreset(p.id)}
            >
              <AvatarIcon icon={`preset:${p.id}`} kind="connection" name={p.label} size="sm" />
              <span class="w-full truncate text-[10px] text-muted-foreground">{p.label}</span>
            </button>
          {/each}
        </div>
      </div>

      <div class="space-y-1.5">
        <label class="label mb-0" for="icon-glyph-input">Emoji or short text</label>
        <div class="flex gap-2">
          <input
            id="icon-glyph-input"
            class="input max-w-[12rem]"
            bind:value={glyphInput}
            placeholder="e.g. ⚡ or AI"
            maxlength="8"
            onkeydown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                applyGlyph();
              }
            }}
          />
          <button type="button" class="btn" onclick={applyGlyph}>Use</button>
        </div>
        <p class="hint">Images are resized to 96×96 locally and stored in the router config (max 64 KB).</p>
      </div>

      {#if error}<p class="text-xs text-red-700 dark:text-red-300" role="alert">{error}</p>{/if}
      <Result result={result && !result.ok ? result : null} />
    </div>

    <Dialog.Footer class="border-t px-5 py-3">
      <button class="btn" type="button" onclick={() => (open = false)}>Cancel</button>
      <button class="btn btn-primary" type="button" disabled={saving} onclick={save}>
        <Save size={15} /> {saving ? 'Saving…' : 'Save icon'}
      </button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
