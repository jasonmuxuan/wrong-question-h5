export type RoleType = 'parent' | 'student' | 'teacher';

export interface ClassRoom {
  id: number;
  name: string;
  grade: string;
  subject: string;
  schedule_weekday: number;
  schedule_time: string;
  auto_trigger: boolean;
  student_count?: number;
}

export interface Student {
  id: number;
  name: string;
  class_id: number;
  class_name?: string;
  note: string;
  student_no: string;
  phone?: string;
  phone_masked: string;
  wrong_count: number;
  practice_count: number;
  practice_ok: number;
  page_count: number;
}

export interface QueueUnit {
  id: number;
  page: number;
  status: 'queued' | 'running' | 'done' | 'failed';
  retrying: boolean;
  error: string;
}

export interface QueueJob {
  id: number;
  kind: string;
  ref_id: number;
  status: JobInfo['status'];
  progress: number;
  total: number;
  message: string;
  error: string | null;
  pause_reason: '' | 'quota' | 'manual' | 'restart';
  engine: string;
  groups: { key: string; title: string; questions: number; units: QueueUnit[] }[];
}

export interface QueueSnapshot {
  concurrency: number;
  limit: number;
  running: number;
  avg_seconds: number | null;
  jobs: QueueJob[];
}

export interface Assignment {
  id: number;
  file: string;
  page_no: number;
  url: string;
  width: number;
  height: number;
  name_read: string;
  no_read: string;
  name_bbox: [number, number, number, number] | null;
  status: '' | 'auto' | 'manual' | 'need';
  reason: string;
  code: string;
  student_id: number | null;
  student_name: string;
  student_no: string;
  candidates: number[];
  blank_after: number[];
}

export type PracticeStatus = 'todo' | 'weak' | 'ok';

export interface PracticeRecord {
  source_key: string;
  title: string;
  stem_text: string;
  options: string[];
  answer_text: string;
  analysis_text: string;
  crop_url: string | null;
  status: PracticeStatus;
  recorded: boolean;
}

export interface CycleCounts {
  uploads_count: number;
  pages_count: number;
  cut_pages_count: number;
  total_cuts: number;
  selected_wrong_cuts: number;
  wrong_items_count: number;
}

export interface Cycle {
  id: number;
  title: string;
  class_id: number;
  class_name?: string;
  grade?: string;
  subject: string;
  start_date: string;
  end_date: string;
  trigger_at: string;
  auto_trigger: boolean;
  book_ids?: number[];
  status: string;
  last_summarized_at?: string | null;
  counts: CycleCounts;
}

export interface CollectLink {
  id: number;
  token: string;
  class_id: number;
  cycle_id: number;
  role: string;
  label: string;
  student_id?: number | null;
  student_name?: string;
  show_roster?: boolean;
  is_cloud?: boolean;
  cloud_url?: string;
  active?: boolean;
  expired?: boolean;
  expires_at: string;
  created_at?: string;
}

export interface QuestionCut {
  id: number;
  page_id: number;
  cycle_id: number;
  student_id: number | null;
  student_name?: string;
  seq_no: number;
  bbox: [number, number, number, number];
  crop_url: string | null;
  preview_text: string;
  is_selected_wrong: boolean;
  structured_status: string;
  wrong_item_id?: number | null;
}

export interface CollectedPage {
  id: number;
  upload_id: number;
  cycle_id: number;
  student_id: number | null;
  student_name: string;
  uploader_role: RoleType;
  note: string;
  original_name: string;
  url: string;
  width: number;
  height: number;
  rotation: number;
  cut_status: string;
  cut_engine: string;
  cut_error?: string;
  cuts: QuestionCut[];
}

export interface WrongItem {
  id: number;
  cut_id: number | null;
  cycle_id: number;
  class_id: number;
  student_id: number | null;
  student_name: string;
  class_name: string;
  cycle_title: string;
  subject: string;
  stem_text: string;
  qtype: string;
  options: string[];
  knowledge_points: string[];
  crop_url: string | null;
  figure_url: string | null;
  figure_orig_url?: string | null;
  figure_source?: string;
  handwritten_summary: string;
  correct_answer?: string;
  solution_analysis?: string;
  error_tags: string[];
  error_analysis: string;
  teach_tip: string;
  status: 'draft' | 'confirmed';
  engine: string;
  model_name?: string;
  duration_ms?: number;
  tokens_used?: number;
}

export interface Book {
  id: number;
  kind: 'book' | 'paper';
  title: string;
  subject: string;
  grade: string;
  edition: string;
  page_count: number;
  has_text_layer: boolean;
  has_outline: boolean;
  page_offset: number;
  parsed_pages: number;
  failed_pages: number;
  question_count: number;
}

export interface BookQuestion {
  id: number;
  book_id: number;
  book_title: string;
  pdf_page: number;
  book_page: number | null;
  label: string;
  stem_text: string;
  qtype: string;
  options: string[];
  difficulty: number;
  knowledge_points: string[];
  answer_text: string;
  analysis_text: string;
  bbox?: [number, number, number, number] | null;
  figure_bbox?: [number, number, number, number] | null;
  crop_url: string | null;
  figure_url: string | null;
  page_url?: string;
  chapter: string;
  verified: boolean;
}

export interface AiVariantRecord {
  id: number;
  wrong_item_id: number | null;
  handout_item_id: number | null;
  stem_text: string;
  options: string[];
  answer_text: string;
  analysis_text: string;
  engine: string;
  model_name: string;
  created_at: string;
}

export interface HandoutItem {
  id: number;
  handout_id: number;
  wrong_item_id: number | null;
  sort_key: number;
  origin: 'book_match' | 'manual_search' | 'ai_variant' | 'original_only';
  book_question_id: number | null;
  custom_stem: string;
  custom_options: string[];
  custom_answer: string;
  custom_analysis: string;
  match_score: number;
  match_reason: string;
  included: boolean;
  wrong_item: WrongItem | null;
  book_question: BookQuestion | null;
  candidates: Array<{ id: number; book_id?: number; label: string; pdf_page: number; book_title: string; stem_text: string; score: number }>;
  ai_variants?: AiVariantRecord[];
  generated_variant?: AiVariantRecord | null;
}

export interface Handout {
  id: number;
  title: string;
  subtitle: string;
  cycle_id: number | null;
  class_id: number | null;
  group_mode: 'by_knowledge' | 'by_student' | 'flat';
  include_original: boolean;
  include_error_analysis: boolean;
  setter_report_json?: string;
  status: string;
  cycle_title?: string;
  class_name?: string;
  book_ids?: number[];
  books?: Array<{ id: number; title: string; subject: string }>;
  match_strategy?: 'best' | 'priority' | 'balanced';
  match_threshold?: number | null;
  item_count: number;
  items?: HandoutItem[];
  created_at?: string;
  updated_at?: string;
}

export interface EngineInfo {
  name: string;
  label: string;
  kind: string;
  model?: string;
  configured: boolean;
  note: string;
}

export interface EngineRunItem {
  id: number;
  task_label: string;
  engine: string;
  engine_label: string;
  model: string;
  status: string;
  duration_ms: number;
  image_count: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  error?: string;
  created_at: string;
}

export interface TelemetrySummary {
  active: Array<{
    run_id: string;
    task_label: string;
    engine: string;
    engine_label: string;
    model: string;
    current_item: number;
    total_items: number;
    total_tokens: number | null;
    elapsed_ms: number;
  }>;
  latest: EngineRunItem | null;
  totals: {
    runs: number;
    total_duration_ms: number;
    total_images: number;
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
  };
  recent: EngineRunItem[];
  defaults: {
    cut?: { engine: string; label: string; model: string };
    parse?: { engine: string; label: string; model: string };
  };
}

export interface BookParseBatch {
  id: number;
  pages_spec: string;
  pages: number[];
  page_count: number;
  question_count: number;
  engine: string;
  model_name: string;
  created_at: string;
  synthetic?: boolean;
}

export interface BookParsedPageSummary {
  pdf_page: number;
  question_count: number;
  updated_at: string;
}

export interface JobInfo {
  id: number;
  kind: string;
  status: 'queued' | 'running' | 'paused' | 'done' | 'failed' | 'canceled';
  progress: number;
  total: number;
  message: string;
  error?: string | null;
  pause_reason?: string;
  result?: Record<string, unknown> | null;
}
