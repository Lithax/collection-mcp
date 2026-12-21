<script>
  // Subtle, CSP-safe icon badge for identities, connections, groups, and profiles.
  // Supports built-in SVG provider marks (Anthropic, OpenAI, Google, Z.AI, Qwen, DeepSeek),
  // Lucide general icons, short text/emoji glyphs, and resized raster data URLs.
  // When `editable` is true, hovering or focusing reveals a subtle pencil edit overlay.
  import Bot from '@lucide/svelte/icons/bot';
  import Code from '@lucide/svelte/icons/code';
  import Cpu from '@lucide/svelte/icons/cpu';
  import Crown from '@lucide/svelte/icons/crown';
  import Folder from '@lucide/svelte/icons/folder';
  import Globe from '@lucide/svelte/icons/globe';
  import KeyRound from '@lucide/svelte/icons/key-round';
  import Laptop from '@lucide/svelte/icons/laptop';
  import Layers from '@lucide/svelte/icons/layers';
  import Pencil from '@lucide/svelte/icons/pencil';
  import Server from '@lucide/svelte/icons/server';
  import Shield from '@lucide/svelte/icons/shield';
  import Sparkles from '@lucide/svelte/icons/sparkles';
  import Terminal from '@lucide/svelte/icons/terminal';
  import User from '@lucide/svelte/icons/user';
  import Wrench from '@lucide/svelte/icons/wrench';
  import Zap from '@lucide/svelte/icons/zap';
  import { resolveIcon } from '../../lib/icons.js';

  let {
    icon = '',
    kind = 'connection',
    name = '',
    context = {},
    size = 'md',
    editable = false,
    editLabel = '',
    class: extraClass = '',
    onedit = () => {},
  } = $props();

  const resolved = $derived(resolveIcon(icon, kind, name, context));
  const spec = $derived(resolved.spec);

  const LUCIDE_MAP = {
    bot: Bot,
    code: Code,
    cpu: Cpu,
    crown: Crown,
    folder: Folder,
    globe: Globe,
    key: KeyRound,
    laptop: Laptop,
    layers: Layers,
    server: Server,
    shield: Shield,
    sparkles: Sparkles,
    terminal: Terminal,
    user: User,
    wrench: Wrench,
    zap: Zap,
  };

  // Subtle provider tinting that stays crisp and restrained in both light and dark themes.
  const BRAND_STYLE = {
    anthropic: 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-400/15 dark:text-amber-300 dark:border-amber-400/25',
    openai: 'bg-zinc-100 text-zinc-900 border-zinc-300 dark:bg-zinc-100/12 dark:text-zinc-100 dark:border-zinc-100/20',
    google: 'bg-blue-50 text-blue-700 border-blue-200 dark:bg-blue-400/15 dark:text-blue-300 dark:border-blue-400/25',
    zai: 'bg-violet-50 text-violet-700 border-violet-200 dark:bg-violet-400/15 dark:text-violet-300 dark:border-violet-400/25',
    qwen: 'bg-indigo-50 text-indigo-700 border-indigo-200 dark:bg-indigo-400/15 dark:text-indigo-300 dark:border-indigo-400/25',
    deepseek: 'bg-sky-50 text-sky-700 border-sky-200 dark:bg-sky-400/15 dark:text-sky-300 dark:border-sky-400/25',
  };

  const SIZE_BOX = {
    xs: 'h-5 w-5 rounded',
    sm: 'h-6 w-6 rounded-md',
    md: 'h-8 w-8 rounded-lg',
    lg: 'h-10 w-10 rounded-xl',
  };

  const ICON_PX = { xs: 12, sm: 14, md: 16, lg: 20 };
  const PENCIL_PX = { xs: 10, sm: 11, md: 13, lg: 15 };
  const GLYPH_TEXT = { xs: 'text-[10px]', sm: 'text-xs', md: 'text-sm', lg: 'text-base' };

  const boxClass = $derived(SIZE_BOX[size] ?? SIZE_BOX.md);
  const iconPx = $derived(ICON_PX[size] ?? 16);
  const pencilPx = $derived(PENCIL_PX[size] ?? 13);
  const glyphClass = $derived(GLYPH_TEXT[size] ?? 'text-sm');
  const isBrand = $derived(spec.kind === 'preset' && spec.preset in BRAND_STYLE);
  const surfaceClass = $derived(
    isBrand ? BRAND_STYLE[spec.preset] : 'bg-muted/80 text-muted-foreground border-border/80'
  );
  const ariaLabel = $derived(editLabel || `Edit icon for ${name || kind}`);
</script>

{#snippet inner()}
  {#if spec.kind === 'image'}
    <img src={spec.src} alt="" class="h-full w-full object-cover" />
  {:else if spec.kind === 'glyph'}
    <span class="leading-none font-semibold select-none {glyphClass}">{spec.glyph}</span>
  {:else if spec.preset === 'anthropic'}
    <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M12 2.5v19M4.2 7l15.6 10M19.8 7L4.2 17M8.2 3.8l7.6 16.4M15.8 3.8L8.2 20.2" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" />
    </svg>
  {:else if spec.preset === 'openai'}
    <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M12 3.2c2.1 0 3.9 1.2 4.7 3 1.9.1 3.7 1.3 4.3 3.2.7 2 .1 4.2-1.4 5.5.4 1.9-.2 3.9-1.8 5.1-1.6 1.2-3.8 1.3-5.5.4-1.7 1-3.9.9-5.5-.3-1.6-1.2-2.2-3.2-1.8-5.1-1.5-1.3-2.1-3.5-1.4-5.5.6-1.9 2.4-3.1 4.3-3.2.8-1.8 2.6-3.1 4.1-3.1Z"
        stroke="currentColor"
        stroke-width="1.65"
        stroke-linejoin="round"
      />
      <polygon points="12,8.4 15.2,10.2 15.2,13.8 12,15.6 8.8,13.8 8.8,10.2" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
    </svg>
  {:else if spec.preset === 'google'}
    <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M12 2c.7 5.1 4.9 9.3 10 10-5.1.7-9.3 4.9-10 10-.7-5.1-4.9-9.3-10-10 5.1-.7 9.3-4.9 10-10Z" />
    </svg>
  {:else if spec.preset === 'zai'}
    <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M5.5 6.5h13L5.5 17.5h13" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
      <circle cx="19" cy="17.5" r="1.4" fill="currentColor" />
    </svg>
  {:else if spec.preset === 'qwen'}
    <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <circle cx="11.5" cy="11.5" r="6.5" stroke="currentColor" stroke-width="2" />
      <path d="M14.5 14.5 19.5 19.5" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" />
      <path d="M11.5 8v7M8 11.5h7" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.65" />
    </svg>
  {:else if spec.preset === 'deepseek'}
    <svg width={iconPx} height={iconPx} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M3.5 14.5c2-4.8 6.4-7.5 11.2-6.8 2.4.4 4.5 1.8 5.8 3.9-1.7.7-3.4.5-4.7-.4-.8 3.2-3.7 5.8-7.6 6.2-1.8.2-3.5-.3-4.7-1.2-.2-.5-.2-1.1 0-1.7Z"
        stroke="currentColor"
        stroke-width="1.75"
        stroke-linejoin="round"
      />
      <circle cx="13.5" cy="11.2" r="1.15" fill="currentColor" />
      <path d="M4.8 18.2c2.2 1.2 5.4 1.3 8.4.4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.65" />
    </svg>
  {:else}
    {const IconComp = $derived(LUCIDE_MAP[spec.preset] ?? Cpu)}
    <IconComp size={iconPx} />
  {/if}
{/snippet}

{#if editable}
  <button
    type="button"
    class="group relative inline-flex shrink-0 cursor-pointer items-center justify-center overflow-hidden border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60 {boxClass} {surfaceClass} {extraClass}"
    aria-label={ariaLabel}
    title={ariaLabel}
    onclick={(e) => {
      e.stopPropagation();
      onedit();
    }}
  >
    {@render inner()}
    <span
      class="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/55 text-white opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-focus-visible:opacity-100"
      aria-hidden="true"
    >
      <Pencil size={pencilPx} />
    </span>
  </button>
{:else}
  <span
    class="inline-flex shrink-0 items-center justify-center overflow-hidden border {boxClass} {surfaceClass} {extraClass}"
    aria-hidden="true"
  >
    {@render inner()}
  </span>
{/if}
