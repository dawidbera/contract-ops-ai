import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * Merge Tailwind CSS class names cleanly while resolving utility conflicts.
 *
 * @param inputs - Conditional or raw class name inputs.
 * @returns Deduplicated Tailwind class string.
 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
