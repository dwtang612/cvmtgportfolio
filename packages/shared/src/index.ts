export type Color = "W" | "U" | "B" | "R" | "G";

export type InventorySource =
  | "collector_booster"
  | "play_booster"
  | "draft_booster"
  | "set_booster"
  | "singles"
  | "unknown";

export type Finish = "nonfoil" | "foil" | "etched";

export type CardCondition = "NM" | "LP" | "MP" | "HP" | "DMG";

export type RecognizeResult = {
  printing_id: string;
  name: string;
  set: string;
  collector_number: string;
  confidence: number;
  alternates: Array<{
    printing_id: string;
    name: string;
    set: string;
    collector_number: string;
    confidence: number;
  }>;
};
