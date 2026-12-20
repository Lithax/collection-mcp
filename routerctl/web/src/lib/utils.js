// `cn` merges class names; the shadcn-svelte components under components/ui import it from here.
import { clsx } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs) {
  return twMerge(clsx(inputs));
}
