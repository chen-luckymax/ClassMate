import type { Course, Episode } from "../../../shared/api/client";

/** Shelf reuses the generated course/episode types directly. */
export type ShelfCourse = Course;

const EPISODE_SUFFIX_RE = /\s+p\d+(?:\s+.*)?$/i;

/**
 * Clean a full episode title such as
 * "8小时带你快速入门Go语言 p17 17.结构体tag" down to the leaf name
 * when the backend has not supplied `display_title`.
 */
export function cleanEpisodeTitle(title: string, course?: string): string {
  let text = (title || "").trim();
  if (course && text.startsWith(course)) {
    text = text.slice(course.length).trim();
  }
  text = text.replace(EPISODE_SUFFIX_RE, "").trim();
  return text || (title || "").trim();
}

/** Leaf title: prefer backend `display_title`, fall back to the cleaned title. */
export function episodeLeafTitle(episode: Episode | undefined, course?: string): string {
  if (!episode) return "";
  const raw = (episode.display_title || "").trim();
  return raw || cleanEpisodeTitle(episode.title, course);
}

export function latestEpisode(course: Course): Episode | undefined {
  return course.episodes?.[0];
}

export function coursePercent(course: Course): number {
  return Math.round((latestEpisode(course)?.progress ?? 0) * 100);
}

/** Completed when every episode is done, or the latest progress is ~100%. */
export function isCourseCompleted(course: Course): boolean {
  if (course.episode_count > 0 && course.completed_count >= course.episode_count) return true;
  return coursePercent(course) >= 100;
}

/** In progress: anything that is not completed (has progress or not started). */
export function isCourseActive(course: Course): boolean {
  return !isCourseCompleted(course);
}
