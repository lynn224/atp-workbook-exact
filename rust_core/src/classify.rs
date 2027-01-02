use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
pub struct PhotoClassification {
    pub suggested_group_code: Option<String>,
    pub group_code: Option<String>,
    pub suggested_status: Option<String>,
    pub status: Option<String>,
    pub sheet_number: Option<usize>,
    pub state: String,
    pub needs_review: bool,
    pub reason: Option<String>,
    pub detection_source: Option<String>,
    pub detection_confidence: String,
}

fn upper_words(text: &str) -> Vec<String> {
    text.replace('\\', "/")
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_uppercase())
        .collect()
}

fn path_parts(text: &str) -> Vec<String> {
    text.replace('\\', "/")
        .split('/')
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

fn has_word(words: &[String], target: &str) -> bool {
    words.iter().any(|w| w == target)
}

fn extract_status(words: &[String], workflow: &str) -> Option<String> {
    if workflow == "punchlist" {
        let b = has_word(words, "BEFORE");
        let a = has_word(words, "AFTER");
        if b && !a {
            return Some("BEFORE".to_string());
        }
        if a && !b {
            return Some("AFTER".to_string());
        }
        return None;
    }
    let open = has_word(words, "TERBUKA") || has_word(words, "OPEN");
    let closed = has_word(words, "TERTUTUP") || has_word(words, "CLOSED");
    if open && !closed {
        return Some("TERBUKA".to_string());
    }
    if closed && !open {
        return Some("TERTUTUP".to_string());
    }
    None
}

fn extract_digits_after(words: &[String], idx: usize) -> Option<String> {
    if idx + 1 >= words.len() {
        return None;
    }
    let mut j = idx + 1;
    if words[j] == "NEW" || words[j] == "EXT" {
        j += 1;
    }
    if j >= words.len() {
        return None;
    }
    let cand = &words[j];
    if !cand.is_empty() && cand.len() <= 4 && cand.chars().all(|c| c.is_ascii_digit()) {
        return Some(cand.clone());
    }
    None
}

fn extract_pole_group(words: &[String]) -> Option<String> {
    let is_ext = has_word(words, "EXT");
    for (i, w) in words.iter().enumerate() {
        let norm = w.replace('0', "O").replace('1', "I");
        if norm == "POLE" || w == "POLE" {
            if let Some(num) = extract_digits_after(words, i) {
                return Some(if is_ext {
                    format!("POLE_EXT_{}", num)
                } else {
                    format!("POLE_{}", num)
                });
            }
            return Some(if is_ext {
                "POLE_EXT".to_string()
            } else {
                "POLE_UMUM".to_string()
            });
        }
        if w.starts_with("POLE") && w.len() > 4 {
            let rest = &w[4..];
            if rest.chars().all(|c| c.is_ascii_digit()) && rest.len() <= 4 {
                return Some(if is_ext {
                    format!("POLE_EXT_{}", rest)
                } else {
                    format!("POLE_{}", rest)
                });
            }
        }
    }
    None
}

fn extract_fat_line(words: &[String]) -> Option<String> {
    for (i, w) in words.iter().enumerate() {
        if w == "FAT" && i + 1 < words.len() {
            let next = &words[i + 1];
            if next == "LINE" && i + 2 < words.len() {
                let code = &words[i + 2];
                if code.chars().all(|c| c.is_ascii_alphabetic()) {
                    return Some(code.clone());
                }
            } else if next.chars().all(|c| c.is_ascii_alphabetic()) {
                return Some(next.clone());
            } else if next.starts_with("LINE") && next.len() > 4 {
                let code = &next[4..];
                if code.chars().all(|c| c.is_ascii_alphabetic()) {
                    return Some(code.to_string());
                }
            }
        }
    }
    None
}

fn extract_fdt(words: &[String]) -> Option<String> {
    for (i, w) in words.iter().enumerate() {
        if w == "FDT" && i + 1 < words.len() {
            return Some(words[i + 1].clone());
        }
        if w.starts_with("FDT") && w.len() > 3 {
            return Some(w[3..].to_string());
        }
    }
    None
}

fn extract_after_splitter(rel_path: &str) -> Option<String> {
    let mut found: Vec<String> = Vec::new();
    for part in path_parts(rel_path) {
        let up = part.to_uppercase();
        if up == "1" || up == "2" || up == "3" {
            found.push(up);
            continue;
        }
        let ws = upper_words(&up);
        for (i, w) in ws.iter().enumerate() {
            if (w == "SPL" || w == "SPLITTER") && i + 1 < ws.len() {
                let n = &ws[i + 1];
                if n == "1" || n == "2" || n == "3" {
                    found.push(n.clone());
                }
            } else if let Some(rest) = w.strip_prefix("SPL") {
                if rest == "1" || rest == "2" || rest == "3" {
                    found.push(rest.to_string());
                }
            }
        }
    }
    found.dedup();
    if found.len() == 1 {
        Some(found[0].clone())
    } else {
        None
    }
}

fn extract_opm(rel_path: &str, words: &[String]) -> (Option<String>, Option<usize>) {
    let mut parent: Option<String> = None;
    let mut sheet_num: Option<usize> = None;

    for part in path_parts(rel_path) {
        let ws = upper_words(&part);
        // OPM LINE A / OPM FAT A / OPM FAT A01
        if ws.len() >= 3 && ws[0] == "OPM" && (ws[1] == "LINE" || ws[1] == "FAT") {
            let tok = &ws[2];
            if tok.len() == 1 && tok.chars().all(|c| c.is_ascii_alphabetic()) {
                parent = Some(tok.clone());
            } else if tok.len() >= 2 && tok.chars().next().map(|c| c.is_ascii_alphabetic()).unwrap_or(false) {
                let num_part = &tok[1..];
                if num_part.chars().all(|c| c.is_ascii_digit()) {
                    parent = Some(tok[..1].to_string());
                    sheet_num = num_part.parse::<usize>().ok();
                }
            }
        }
        // Folder anak A01 / B02
        if ws.len() == 1 && ws[0].len() >= 2 {
            let tok = &ws[0];
            let first = tok.chars().next().unwrap();
            let rest = &tok[1..];
            if first.is_ascii_alphabetic() && rest.chars().all(|c| c.is_ascii_digit()) {
                if parent.is_none() {
                    parent = Some(first.to_string());
                }
                if sheet_num.is_none() {
                    sheet_num = rest.parse::<usize>().ok();
                }
            }
        }
    }

    if parent.is_none() {
        for (i, w) in words.iter().enumerate() {
            if w == "OPM" && i + 2 < words.len() && (words[i + 1] == "FAT" || words[i + 1] == "LINE") {
                let tok = &words[i + 2];
                if let Some(first) = tok.chars().next() {
                    if first.is_ascii_alphabetic() {
                        parent = Some(first.to_string());
                        let rest = &tok[1..];
                        if !rest.is_empty() && rest.chars().all(|c| c.is_ascii_digit()) {
                            sheet_num = rest.parse::<usize>().ok();
                        }
                    }
                }
            }
        }
    }

    (parent, sheet_num)
}

pub fn classify_photo(workflow: &str, relative_path: &str) -> PhotoClassification {
    let wf = workflow.trim().to_lowercase();
    let words = upper_words(relative_path);
    let suggested_status = extract_status(&words, &wf);
    let mut sheet_number: Option<usize> = None;

    let suggested_group = match wf.as_str() {
        "pole" => extract_pole_group(&words),
        "fat_line" => extract_fat_line(&words),
        "fdt" => extract_fdt(&words),
        "after_splitter" => extract_after_splitter(relative_path),
        "opm_fat" => {
            let (p, n) = extract_opm(relative_path, &words);
            sheet_number = n;
            p
        }
        _ => None,
    };

    let (state, needs_review, reason) = match wf.as_str() {
        "pole" if suggested_group.is_none() => (
            "NEEDS_REVIEW".to_string(),
            true,
            Some("Identitas Pole tidak ditemukan pada nama folder/file; isi atau koreksi kode Pole.".to_string()),
        ),
        "fat_line" if suggested_group.is_none() => (
            "NEEDS_REVIEW".to_string(),
            true,
            Some("Kode grup FAT Line tidak ditemukan pada nama folder/file.".to_string()),
        ),
        "fat_line" if suggested_status.is_none() => (
            "NEEDS_REVIEW".to_string(),
            true,
            Some("Status TERBUKA/TERTUTUP tidak ditemukan pada nama folder/file.".to_string()),
        ),
        "opm_fat" if suggested_group.is_none() => (
            "NEEDS_REVIEW".to_string(),
            true,
            Some("Kode Line OPM tidak ditemukan pada nama folder/file; isi atau koreksi kode Line.".to_string()),
        ),
        "punchlist" if suggested_status.is_none() => (
            "NEEDS_REVIEW".to_string(),
            true,
            Some("Tahap BEFORE/AFTER tidak dapat dipastikan dari nama folder/file.".to_string()),
        ),
        _ => ("READY".to_string(), false, None),
    };

    let has_group = suggested_group.is_some();
    PhotoClassification {
        group_code: suggested_group.clone(),
        suggested_group_code: suggested_group,
        status: suggested_status.clone(),
        suggested_status,
        sheet_number,
        state,
        needs_review,
        reason,
        detection_source: if has_group {
            Some("filename_or_folder".to_string())
        } else {
            None
        },
        detection_confidence: if has_group {
            "high".to_string()
        } else {
            "unknown".to_string()
        },
    }
}

pub fn pole_sheet_title(group_code: &str) -> String {
    let up = group_code.trim().to_uppercase();
    if let Some(rest) = up.strip_prefix("POLE_EXT_") {
        return format!("EXT POLE {}", rest);
    }
    if let Some(rest) = up.strip_prefix("POLE_") {
        return format!("POLE {}", rest);
    }
    up.replace('_', " ")
}
