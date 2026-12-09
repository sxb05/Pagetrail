import type { FlexCarouselItem } from '../components/FlexCarousel';

/**
 * Pagetrail landing-page showcase.
 * All artwork is self-hosted under /public/showcase and is illustrative UI,
 * not a screenshot or claim that a planned feature is already available.
 */
export const pagetrailShowcaseItems: FlexCarouselItem[] = [
  {
    src: '/showcase/repository-intelligence.svg',
    alt: 'Illustrative Pagetrail repository intelligence workspace showing a repository tree, branch metadata and inspection evidence.',
    title: 'Repository Intelligence',
    subtitle: 'Read-only repository understanding and source-linked findings'
  },
  {
    src: '/showcase/project-knowledge.svg',
    alt: 'Illustrative Pagetrail project knowledge workspace showing uploaded documents and retrieved evidence chunks.',
    title: 'Project Knowledge',
    subtitle: 'Project-scoped documents, semantic search and grounded answers'
  },
  {
    src: '/showcase/engineering-intelligence.svg',
    alt: 'Illustrative Pagetrail engineering intelligence workspace showing a pull request diff, CI status and issue triage.',
    title: 'Engineering Intelligence',
    subtitle: 'Pull requests, commits, issues and CI investigation'
  },
  {
    src: '/showcase/resilient-ai-runtime.svg',
    alt: 'Illustrative Pagetrail AI runtime showing selected-model-first routing and compatible provider fallbacks.',
    title: 'Resilient AI Runtime',
    subtitle: 'Task 02.6 · Multi-provider routing and safe failover'
  },
  {
    src: '/showcase/project-coordinator.svg',
    alt: 'Concept illustration of meeting notes converted into proposed project tasks with owners and due dates.',
    title: 'Project Coordinator',
    subtitle: 'Coming next · Task 03 · Approval-controlled project operations'
  },
  {
    src: '/showcase/remediation-validation.svg',
    alt: 'Concept illustration of a proposed code patch with test validation and a human approval gate.',
    title: 'Remediation & Validation',
    subtitle: 'Planned · Task 04 · Review diffs, validate fixes and prepare PRs'
  },
  {
    src: '/showcase/engineering-operations.svg',
    alt: 'Concept illustration of a unified engineering operations dashboard with project, pull request, CI and approval status.',
    title: 'Engineering Operations',
    subtitle: 'Planned · Task 05 · One view of project and engineering health'
  }
];
