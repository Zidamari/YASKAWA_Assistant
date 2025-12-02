# Yaskawa Assistant for Robot Manuals (RAG + Local LLM)

A local Retrieval-Augmented Generation (RAG) assistant designed to answer technical questions using Yaskawa Industrial Robot manuals.  
This tool runs entirely offline using **Ollama** and **ChromaDB**, ensuring privacy and zero API costs.

**Note: NO MANUALS WAS INCLUDED IN THIS REPOSITORY**

---

## Prerequisites

### 1. Install Ollama
Download and install Ollama for your operating system.  
Ollama is the engine that runs the local AI models.

### 2. Selecting a LLM model
Model names often include a parameter size:

- **Low (e.g., 3b)** — fast, uses less RAM/VRAM. Suitable for older laptops.  
- **Medium (e.g., 7b–8b)** — balanced speed and intelligence.  
- **High (e.g., 70b)** — extremely powerful but requires enterprise-level hardware.


This project uses **Phi-3 Mini (3.8b)** due to hardware constraints.


### 3. Pull the Required Models
Run the following commands in your terminal:

#### Large Language Model (for reasoning & answering)

    ollama pull phi3:3.8b

#### Embedding Model (for vector search in the database)

    ollama pull nomic-embed-text

---

## Installation

### 1. Clone the Repository
    cd path/to/your/folder
    git clone https://github.com/Zidamari/YASKAWA_Assistant
    cd YASKAWA_Assistant

### 2. Create a Virtual Environment (Recommended)

    python -m venv venv
    source venv/bin/activate     # Linux/Mac
    venv\Scripts\activate        # Windows

### 3. Install Python Dependencies

    pip install -r requirements.txt

Required packages include:

- `flask`
- `chromadb`
- `ollama`
- `pymupdf`
- `pywebview`

---

## Usage

### Step 1: Add Manuals
Place your PDF manuals inside the **`Manuals/`** folder.  
Subfolders are allowed. The code allows for Subfolders for different robots.
Refer to folderimg.png in asset folder in repo.

### Step 2: Ingest Data
Convert the PDFs into searchable chunks and store them in ChromaDB:

    python ingest.py

The script automatically slices text (including tables) and saves embeddings to `chroma_db/`.

**This step takes a while, depending on volume of Manuals given for the first run.**

### Step 3: Run the Assistant

#### Option A — Terminal

    python server.py

#### Option B — Batch File (Windows)
Double-click `Launch.bat` 

Both of these options will open a GUI-based Chatbot interface.
Select the dropdown of the system you wish to enquire. 

---

# Development Roadmap

## In Progress

- **Hyperlinking Fixes**  
  Improve file linking to open exact PDF pages, not just the file. Right now, it is just randomly selects a page number. 

- **User Feedback Integration**  
  Add thumbs up/down to rate response quality, to create a closed loop system.

- **Contextual Memory**  
  Short-term chat memory to support follow-up questions.

- **Figure Support**  
  Extract and display images and diagrams from manuals.

- **Hallucination Guardrails**  
  Encourage the model to say “I don't know” when retrieval fails.

- **Testing & Cleanup**  
  Remove retrieval metrics and improve test coverage.

- **Development of YASKAWA LLM model**  
  Develop own bespoke LLM model that understands YASKAWA semantic and syntax.
---

# Known Issues

### 1. Memory Leak During Ingestion
`ingest.py` may leave orphan Python processes.

**Temporary Workaround:**  
Uses `taskkill /F /IM python.exe` (Windows) or platform-specific cleanup commands.

### 2. Context Misunderstanding
Semantic search may retrieve unrelated sections (e.g., “General Safety” when asking for specific error codes) due to keyword overlap.

---
