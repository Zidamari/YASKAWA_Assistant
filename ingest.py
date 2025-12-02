import os
import sys
import gc
import json
import hashlib
import statistics
import signal
import atexit
import subprocess
import time
from datetime import datetime
import psutil
import ollama
import chromadb
import fitz  # PyMuPDF
import pymupdf4llm
import re

# --- CONFIGURATION ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DOCS_FOLDER = os.path.join(BASE_DIR, "Manuals")
DB_FOLDER = os.path.join(BASE_DIR, "chroma_db")
TRACKING_FILE = os.path.join(BASE_DIR, "ingestion_history.json")
EMBED_MODEL = "nomic-embed-text"

# --- TRACKING FUNCTIONS ---
def get_file_hash(filepath):
    hasher = hashlib.md5()
    try:
        with open(filepath, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b""):
                hasher.update(chunk)
        return hasher.hexdigest()
    except Exception as e:
        print(f"Could not hash {filepath}: {e}")
        return None

def load_tracking_data():
    if os.path.exists(TRACKING_FILE):
        try:
            with open(TRACKING_FILE, 'r') as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_tracking_data(data):
    try:
        with open(TRACKING_FILE, 'w') as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"Could not save tracking file: {e}")

def scan_folder_structure(base_folder):
    structure = {}
    if not os.path.exists(base_folder): return structure
    for root, dirs, files in os.walk(base_folder):
        rel_path = os.path.relpath(root, base_folder)
        if rel_path == '.': rel_path = 'root'
        pdf_files = [f for f in files if f.lower().endswith('.pdf')]
        if pdf_files:
            structure[rel_path] = {}
            for pdf_file in pdf_files:
                full_path = os.path.join(root, pdf_file)
                file_hash = get_file_hash(full_path)
                structure[rel_path][pdf_file] = {'hash': file_hash, 'path': full_path}
    return structure

def compare_structures(old_structure, new_structure):
    changes = {'new_folders': [], 'new_files': {}, 'modified_files': {}, 'deleted_files': {}}
    old_folders = set(old_structure.keys())
    new_folders = set(new_structure.keys())
    changes['new_folders'] = list(new_folders - old_folders)
    for folder in new_folders:
        if folder not in old_structure:
            changes['new_files'][folder] = list(new_structure[folder].keys())
        else:
            old_files = set(old_structure[folder].keys())
            new_files = set(new_structure[folder].keys())
            new_file_list = list(new_files - old_files)
            if new_file_list: changes['new_files'][folder] = new_file_list
            modified = []
            for filename in (new_files & old_files):
                if old_structure[folder][filename].get('hash') != new_structure[folder][filename].get('hash'):
                    modified.append(filename)
            if modified: changes['modified_files'][folder] = modified
    for folder in old_folders:
        if folder in new_folders:
            old_files = set(old_structure[folder].keys())
            new_files = set(new_structure[folder].keys())
            deleted = list(old_files - new_files)
            if deleted: changes['deleted_files'][folder] = deleted
    return changes

def remove_deleted_files_from_db(collection, deleted_files):
    if not deleted_files: return 0
    removed_count = 0
    for folder, files in deleted_files.items():
        for filename in files:
            try:
                results = collection.get(where={"source": filename})
                if results['ids']:
                    collection.delete(ids=results['ids'])
                    removed_count += len(results['ids'])
                    print(f"Removed {len(results['ids'])} chunks: {filename}")
            except Exception: pass
    return removed_count

# --- CLEANUP ---
def cleanup_processes():
    try:
        parent_pid = os.getpid()
        if os.name == 'nt':
            os.system(f'taskkill /F /PID {parent_pid} /T')
    except Exception: pass

def recursive_markdown_splitter(text, max_length=1000, overlap=200):
    """
    Detects tables, extracts headers, and slices long tables into smaller chunks
    while ensuring the header is repeated for every chunk.
    """

    table_pattern = r'((?:\|.*\|(?:\n|$))+)'
    parts = re.split(table_pattern, text)
    
    final_chunks = []
    
    for part in parts:
        if not part.strip(): continue
        

        if part.strip().startswith('|') and '|' in part.split('\n')[0]:
            rows = [r for r in part.strip().split('\n') if r.strip()]
        
            if len(rows) < 2:
                final_chunks.append(part)
                continue
                
            header = rows[0]
            separator = rows[1] if '---' in rows[1] else None
            start_data_idx = 2 if separator else 1
            
        
            current_table_chunk = [header]
            if separator: current_table_chunk.append(separator)
            
            current_len = sum(len(r) for r in current_table_chunk)
            
            for row in rows[start_data_idx:]:
                if current_len + len(row) > max_length:
                    final_chunks.append("\n".join(current_table_chunk))
                    current_table_chunk = [header]
                    if separator: current_table_chunk.append(separator)
                    current_table_chunk.append(row)
                    current_len = sum(len(r) for r in current_table_chunk)
                else:
                    current_table_chunk.append(row)
                    current_len += len(row)
            
            if current_table_chunk:
                final_chunks.append("\n".join(current_table_chunk))
                
        else:
            separators = ["\n# ", "\n## ", "\n### ", "\n\n", "\n", ". "]
            split_blocks = [part]
            for sep in separators:
                new_blocks = []
                for block in split_blocks:
                    if len(block) > max_length:
                        sub_splits = block.split(sep)
                        if sep.strip() == "":
                            sub_splits = [s + sep for s in sub_splits if s]
                        else:
                            sub_splits = [s + sep.strip() for s in sub_splits if s]
                        new_blocks.extend(sub_splits)
                    else:
                        new_blocks.append(block)
                split_blocks = new_blocks
            
            current_text_chunk = []
            current_len = 0
            for block in split_blocks:
                if current_len + len(block) > max_length:
                    final_chunks.append("".join(current_text_chunk).strip())
                    
                    overlap_buf = []
                    ov_len = 0
                    for b in reversed(current_text_chunk):
                        if ov_len + len(b) < overlap:
                            overlap_buf.insert(0, b)
                            ov_len += len(b)
                        else: break
                    current_text_chunk = overlap_buf + [block]
                    current_len = ov_len + len(block)
                else:
                    current_text_chunk.append(block)
                    current_len += len(block)
            if current_text_chunk:
                final_chunks.append("".join(current_text_chunk).strip())

    return final_chunks

def process_pdf_file(filepath, filename, folder_name, chunk_size=1000, batch_size=100):
    documents, metadatas, ids = [], [], []
    doc_id_counter = 0
    
    print(f"Processing: {filename}")
    print("  " + "-" * 58)
    
    try:
        with fitz.open(filepath) as doc:
            print(f"    → [1/3] Analyzing rotation...")
            for page in doc:
                try:
                    d = page.get_text("dict")
                    if d["blocks"]:
                        dirs = [l["dir"] for b in d["blocks"] if "lines" in b for l in b["lines"] if "dir" in l]
                        if dirs and abs(statistics.mode(dirs)[0]) < 0.1: page.set_rotation(page.rotation + 90)
                except: pass

            print(f"    → [2/3] Converting to Markdown...")
            full_md = pymupdf4llm.to_markdown(doc)
            
            pages_content = full_md.split('-----')
            print(f"    → [3/3] Chunking {len(pages_content)} pages...")
            
            for page_num, page_md in enumerate(pages_content, start=1):
                if not page_md.strip(): continue
                
                section = "General"
                for line in page_md.split('\n'):
                    if line.startswith('#'): section = line.lstrip('#').strip()[:50]; break
            
                chunks = recursive_markdown_splitter(page_md, chunk_size, overlap=200)
                
                for i, chunk in enumerate(chunks):
                    if not chunk.strip(): continue
                    documents.append(chunk)
                    metadatas.append({
                        "source": filename,
                        "folder": folder_name,
                        "page": page_num,
                        "section": section,
                        "chunk_id": f"{filename}_p{page_num}_c{i}"
                    })
                    ids.append(f"{folder_name}_{filename}_{doc_id_counter}")
                    doc_id_counter += 1
            
            print(f"Generated {len(documents)} chunks")
            
    except Exception as e:
        print(f"Error: {e}")
        
    return documents, metadatas, ids

# --- MAIN ---
def process_files(files_to_process, chunk_size=1000, batch_size=100):
    all_docs, all_metas, all_ids = [], [], []
    total = sum(len(f) for f in files_to_process.values())
    count = 0
    for folder, files in files_to_process.items():
        print(f"{folder}")
        for fname, fpath in files:
            count += 1
            print(f"[{count}/{total}] ", end="")
            d, m, i = process_pdf_file(fpath, fname, folder, chunk_size, batch_size)
            all_docs.extend(d); all_metas.extend(m); all_ids.extend(i)
            gc.collect()
    return all_docs, all_metas, all_ids

def add_embeddings(collection, docs, metas, ids):
    if not docs: return
    print(f"\nEmbedding {len(docs)} chunks...")
    BATCH = 50
    for i in range(0, len(docs), BATCH):
        end = min(i+BATCH, len(docs))
        print(f"\r  Batch {i//BATCH + 1}/{(len(docs)+BATCH-1)//BATCH}...", end="")
        try:
            embeds = [ollama.embeddings(model=EMBED_MODEL, prompt=d)["embedding"] for d in docs[i:end]]
            collection.add(ids=ids[i:end], embeddings=embeds, documents=docs[i:end], metadatas=metas[i:end])
        except Exception as e: print(f" Error: {e}")
        if (i//BATCH) % 10 == 0:
             gc.collect()
    print("\nDone.")

def build_database():
    print("="*60 + "\n  YASKAWA INGEST (Row Slicing Mode)\n" + "="*60)
    
    if not os.path.exists(DOCS_FOLDER): print("No Manuals folder"); return
    structure = scan_folder_structure(DOCS_FOLDER)
    if not structure: print("No PDFs"); return
    
    client = chromadb.PersistentClient(path=DB_FOLDER)
    collection = client.get_or_create_collection("manuals_db")
    
    if collection.count() == 0:
        print("DB Empty. Forcing Rebuild.")
        changes = {'new_files': {k: list(v.keys()) for k,v in structure.items()}, 'modified_files': {}, 'deleted_files': {}}
        has_changes = True
    else:
        tracking = load_tracking_data()
        changes = compare_structures(tracking.get('structure', {}), structure)
        has_changes = any(changes.values())
    
    if has_changes:
        print("Changes detected.")
        mode = input("[1] Update  [2] Full Rebuild: ").strip()
        
        files_to_process = {}
        if mode == '2':
            client.delete_collection("manuals_db")
            collection = client.get_or_create_collection("manuals_db")
            files_to_process = {k: [(n, d['path']) for n, d in v.items()] for k, v in structure.items()}
        else:
            remove_deleted_files_from_db(collection, changes['deleted_files'])
            remove_deleted_files_from_db(collection, changes['modified_files'])
            for cat in ['new_files', 'modified_files']:
                for f, files in changes[cat].items():
                    if f not in files_to_process: files_to_process[f] = []
                    for n in files: files_to_process[f].append((n, structure[f][n]['path']))
        
        if files_to_process:
            d, m, i = process_files(files_to_process)
            add_embeddings(collection, d, m, i)
            save_tracking_data({'structure': structure, 'last_updated': datetime.now().isoformat(), 'total_chunks': collection.count()})
    else:
        print("Up to date.")

if __name__ == "__main__":
    try: build_database()
    finally: cleanup_processes()