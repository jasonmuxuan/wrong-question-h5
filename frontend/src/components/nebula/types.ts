export interface GraphNode {
  id: string;
  course: string;
  subject: string;
  name: string;
  path: string[];
  wrong_count: number;
  wrong_item_ids: number[];
  pending_item_ids: number[];
}

export interface GraphEdge {
  a: string;
  b: string;
  type: 'tree' | 'co' | 'cross';
  weight: number;
  wrong_item_ids: number[];
  status: 'confirmed' | 'pending';
}

export interface GraphItem {
  id: number;
  student_id: number | null;
  student_name: string;
  class_id: number;
  class_name: string | null;
  cycle_id: number;
  cycle_title: string | null;
}

export interface KnowledgeGraph {
  stats: { wrong_items: number; kps: number; cross_items: number; unmapped_items: number };
  nodes: GraphNode[];
  edges: GraphEdge[];
  items: GraphItem[];
  unmapped: Array<{ wrong_item_id: number; raw: string[] }>;
}

export interface KpRef {
  id: string;
  course: string;
  subject: string;
  kp_path: string;
  name: string;
  is_primary: boolean;
  status: 'confirmed' | 'pending';
}

export interface ItemKps {
  course: string | null;
  courses: string[];
  kps: KpRef[];
  raw: string[];
  /** raw 中在知识点树里找不到的名称 */
  unmatched: string[];
}

/** 布局与筛选后的星：x/y 为世界坐标，visible 为当前筛选范围内的错题 id。 */
export interface Star extends GraphNode {
  x: number;
  y: number;
  phase: number;
  on: boolean;
  visible: number[];
  pending: boolean;
}

export interface Link {
  a: Star;
  b: Star;
  type: GraphEdge['type'];
  pending: boolean;
  ids: number[];
  on: boolean;
}

export interface Group {
  course: string;
  label: string;
  color: string;
}

export interface Scene {
  stars: Star[];
  links: Link[];
  groups: Group[];
  byId: Map<string, Star>;
  colorOf: (course: string) => string;
}

export interface Filter {
  student: string;
  cycle: string;
  cross: boolean;
  off: Set<string>;
}

export interface Filtered {
  itemIds: number[];
  crossCount: number;
  wrong: Star[];
}
