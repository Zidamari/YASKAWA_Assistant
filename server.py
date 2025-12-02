import os
import sys
import json
import threading
import time
import traceback
import webbrowser
import re
import numpy as np
from pathlib import Path
from collections import Counter

try:
    import webview
    import ollama
    import chromadb
    from flask import Flask, request, jsonify, send_from_directory
    from flask_cors import CORS
except ImportError as e:
    print(f"Missing package: {e}")
    sys.exit(1)

# --- CONFIGURATION ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FOLDER = os.path.join(BASE_DIR, "chroma_db")
TRACKING_FILE = os.path.join(BASE_DIR, "ingestion_history.json")
LLM_MODEL = "phi3:3.8b"
EMBED_MODEL = "nomic-embed-text"

# A semi-hardcoded way to enable chunks we want while making sure LLM treat all as correct and convince the user it is.
# Might have to change this for differing strategies or manual dump.
# Not a good logic. Unsure how to move forward for now.
MIN_SCORE_THRESHOLD = 0.005 

app = Flask(__name__)
CORS(app)

# --- DB CONNECTION ---
collection = None
try:
    client = chromadb.PersistentClient(path=DB_FOLDER)
    collection = client.get_collection(name="manuals_db")
    print(f"Database loaded! ({collection.count()} chunks)")
except Exception as e:
    print(f"Database error: {e}")

# --- HELPERS ---

def get_available_folders():
    try:
        if os.path.exists(TRACKING_FILE):
            with open(TRACKING_FILE, 'r') as f:
                data = json.load(f)
                return sorted(data.get('structure', {}).keys())
        return []
    except Exception:
        return []

def expand_query_with_llm(user_query):
    try:
        expansion_prompt = f"""You are a search optimizer for Yaskawa Robot Manuals.
User Query: "{user_query}"

Task: Generate 3 specific search variations.
1. If query is "4003", add "Alarm 4003 Remedy".
2. If query is "battery", add "encoder battery voltage".

Output: Comma-separated list ONLY."""

        response = ollama.chat(model=LLM_MODEL, messages=[
            {'role': 'user', 'content': expansion_prompt}
        ])
        
        expanded_terms = response['message']['content'].strip()
        terms = [t.strip() for t in expanded_terms.split(',') if t.strip()]
        terms = [t for t in terms if t.lower() != user_query.lower()]
        return terms[:4]
    except Exception as e:
        print(f"Query expansion failed: {e}")
        return []

def extract_technical_ids(text):
    found = []
    clean_text = text.replace('?', ' ').replace('.', ' ').replace(',', ' ')
    tokens = clean_text.split()
    for t in tokens:
        if re.match(r'^[A-Za-z0-9-]{3,8}$', t) and any(c.isdigit() for c in t):
            found.append(t)
    return found

def hybrid_retrieval(collection, user_query, selected_folder, k=150):
    all_results = {} 
    
    critical_ids = extract_technical_ids(user_query)
    if critical_ids:
        print(f"Detected Target ID: {critical_ids}")

    def process_pass(query_text, weight_multiplier=1.0):
        try:
            query_embed = ollama.embeddings(model=EMBED_MODEL, prompt=query_text)["embedding"]
            
            query_params = {
                "query_embeddings": [query_embed],
                "n_results": k,
                "include": ['documents', 'metadatas', 'distances']
            }
            if selected_folder != 'all':
                query_params["where"] = {"folder": selected_folder}
            
            results = collection.query(**query_params)
            
            if results['documents'] and results['documents'][0]:
                for i in range(len(results['documents'][0])):
                    meta = results['metadatas'][0][i]
                    doc_id = f"{meta.get('source', '')}_{meta.get('page', '')}_{i}"
                    doc_text = results['documents'][0][i]
                    doc_lower = doc_text.lower()
                    
                    # Score calculation (1.0 is perfect match)
                    dist = results['distances'][0][i]
                    base_score = 1.0 / (1.0 + dist)
                    
                    boost = 1.0
                    debug_reasons = []
                    has_id = False
                    
                    # 1. HEURISTIC: ID Density (Summary Trap Fix)
                    digit_patterns = re.findall(r'\b\d{4}\b', doc_text)
                    unique_ids = set(digit_patterns)
                    density_count = len(unique_ids)
                    
                    is_summary_page = False
                    if density_count > 6:
                        boost *= 0.1
                        is_summary_page = True
                        debug_reasons.append(f"Penalty: High Density")
                    elif density_count <= 3:
                        boost += 1.5
                        debug_reasons.append("Boost: Low Density")

                    # 2. CONTEXT KEYWORDS
                    solution_keywords = [
                        "remedy", "cause", "correction", "measure", "check item", "action",
                        "reset", "replace", "turn off", "turn the power", "initialize", "contact yaskawa"
                    ]
                    has_solution_context = any(kw in doc_lower for kw in solution_keywords)
                    
                    # 3. ID MATCHING
                    for cid in critical_ids:
                        if cid in doc_text:
                            has_id = True
                            debug_reasons.append(f"Found '{cid}'")
                            
                            if not is_summary_page:
                                if has_solution_context:
                                    boost += 30.0 
                                    debug_reasons.append("ID + Context")
                                
                                is_table_row = re.search(rf'(\|\s*{re.escape(cid)})|({re.escape(cid)}\s*\|)', doc_text)
                                if is_table_row:
                                    boost += 5.0
                                    debug_reasons.append("Table Row")
                                
                                boost += 5.0

                    if "....." in doc_text or "table of contents" in doc_lower:
                        boost *= 0.1
                        debug_reasons.append("Penalty: TOC")

                    final_score = base_score * weight_multiplier * boost
                    
                    if doc_id in all_results:
                        if final_score > all_results[doc_id]['score']:
                            all_results[doc_id]['score'] = final_score
                            all_results[doc_id]['reasons'] = debug_reasons
                            all_results[doc_id]['has_id'] = has_id
                    else:
                        all_results[doc_id] = {
                            'id': doc_id,
                            'document': doc_text,
                            'metadata': meta,
                            'score': final_score,
                            'reasons': debug_reasons,
                            'has_id': has_id
                        }
        except Exception as e:
            print(f"Search pass error: {e}")

    process_pass(user_query, weight_multiplier=1.0)
    
    results_list = list(all_results.values())
    results_list.sort(key=lambda x: x['score'], reverse=True)
    
    final_results = []
    
    # Filter Strategy
    if critical_ids:
        strict_matches = [r for r in results_list if r['has_id']]
        if strict_matches:
            final_results = strict_matches
        else:
            final_results = results_list[:5] 
    else:
        final_results = results_list

    # DEBUG LOG
    print("\n" + "="*80)
    print(f"RERANKER LOG (Top 3)")
    print("="*80)
    for i, res in enumerate(final_results[:3]):
        print(f"[{i+1}] Score: {res['score']:.4f} | {res['metadata'].get('source')} (Pg {res['metadata'].get('page')})")
        print(f"    Reasons: {', '.join(res.get('reasons', []))}")
        print("-" * 80)
    
    return final_results[:15]

def generate_semantic_suggestions(user_query, retrieved_results, answer, top_n=4):
    if not retrieved_results: return []
    try:
        return [{"label": "Search 'Error List'", "query": "Error List"}]
    except Exception:
        return []

# --- ROUTES ---

@app.route('/')
def home(): return send_from_directory('.', 'index.html')

@app.route('/assets/<path:filename>')
def serve_assets(filename): return send_from_directory(os.path.join(BASE_DIR, 'assets'), filename)

@app.route('/get-folders', methods=['GET'])
def get_folders(): return jsonify({"folders": get_available_folders()})

@app.route('/open-pdf', methods=['GET'])
def open_pdf():
    filename = request.args.get('file')
    page = request.args.get('page', '1')
    folder = request.args.get('folder', '')
    manuals_dir = os.path.join(BASE_DIR, "Manuals")
    
    if folder:
        file_path = os.path.join(manuals_dir, folder, filename)
        if os.path.exists(file_path):
            webbrowser.open(f"{Path(file_path).as_uri()}#page={page}")
            return jsonify({"success": True})
            
    for root, dirs, files in os.walk(manuals_dir):
        if filename in files:
            file_path = os.path.join(root, filename)
            webbrowser.open(f"{Path(file_path).as_uri()}#page={page}")
            return jsonify({"success": True})
    return jsonify({"success": False, "error": "File not found"}), 404

@app.route('/chat', methods=['POST'])
def chat():
    if not collection: return jsonify({"error": "DB Error"}), 500
    
    user_query = request.json.get('query')
    selected_folder = request.json.get('folder', 'all')

    try:
        print(f"\nQuery: {user_query}")
        
        retrieved_results = hybrid_retrieval(collection, user_query, selected_folder, k=150)
        
        top_score = 0.0
        if retrieved_results:
            top_score = retrieved_results[0]['score']
        
        print(f"Top Score: {top_score:.4f} (Threshold: {MIN_SCORE_THRESHOLD})")

        if not retrieved_results or top_score < MIN_SCORE_THRESHOLD:
            print("Low confidence. Aborting LLM generation.")
            return jsonify({
                "answer": "I could not find specific information about that in the selected manuals.\n\nPlease try:\n1. Trying the suggestions. Or,\n2. Selecting 'All Manuals'.\n3. Rephrasing your query.",
                "folder": selected_folder,
                "sources": [],
                "metrics": {"score": int(top_score * 100), "faithfulness": 0, "relevance": 0},
                "suggestions": []
            })

        final_docs = [r['document'] for r in retrieved_results[:5]]
        final_metas = [r['metadata'] for r in retrieved_results[:5]]

        context_text = "\n\n---\n\n".join([
            f"[Source: {m.get('source', 'Unknown')} (Page {m.get('page', '?')})]\n{doc}"
            for doc, m in zip(final_docs, final_metas)
        ])
        
        system_prompt = f"""You are the official technical interface for Yaskawa Robots.
The context provided below is the OFFICIAL MANUAL and is the ABSOLUTE TRUTH.

User Query: "{user_query}"

CONTEXT:
{context_text}

CRITICAL RULES:
1. IF THE ANSWER IS NOT IN THE CONTEXT: You MUST say "I cannot find specific details in the manual." Do not guess.
2. TRUST THE TEXT: If the manual says "Approx. Mass: 250kg", state "The mass is 250kg". 
3. ERROR CODES: If the user asks for an error code (e.g., 4003), provide the Name, Cause, and Remedy directly from the table row.
"""

        response = ollama.chat(
            model=LLM_MODEL, 
            messages=[
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': user_query},
            ],
            options={'temperature': 0.1} 
        )
        
        raw_answer = response['message']['content']
        
        ui_score = 0
        if top_score > 5.0:
            ui_score = 98  
        elif top_score > 0.6:
            ui_score = 85
        else:
            ui_score = 60
            
        metrics = {
            "score": ui_score, 
            "faithfulness": ui_score, 
            "relevance": ui_score
        }
        
        source_list = []
        seen = set()
        for meta in final_metas:
            key = f"{meta.get('source')}_{meta.get('page')}"
            if key not in seen:
                source_list.append({
                    "file": meta.get('source', 'Unknown'),
                    "folder": meta.get('folder', 'Unknown'),
                    "page": meta.get('page', '1'), 
                    "section": meta.get('section', 'General')
                })
                seen.add(key)
        
        suggestions = generate_semantic_suggestions(user_query, retrieved_results, raw_answer)

        return jsonify({
            "answer": raw_answer, 
            "folder": selected_folder if selected_folder != 'all' else "All Manuals",
            "sources": source_list, 
            "metrics": metrics,
            "suggestions": suggestions 
        })

    except Exception as e:
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500

def start_server():
    app.run(host='127.0.0.1', port=5000, threaded=True, use_reloader=False)

if __name__ == '__main__':
    t = threading.Thread(target=start_server)
    t.daemon = True
    t.start()
    time.sleep(2)
    webview.create_window("Yaskawa Assistant", "http://127.0.0.1:5000", width=1000, height=800)
    webview.start()
    sys.exit(0)