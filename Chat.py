from build_index import Build_index
from models import get_groq, get_embeddings
from extract_and_filter import extract_entities,extract_entities_no_llm,correct_with_fuzzy, post_filter,normalize_specialization
from handles_random_text import greeting_response,is_greeting,is_relevant_query,out_of_scope_response, is_compare_query,offline_message 
from CONSTANT import DISTRICTS,SPECIALIZATIONS, keyword_mapping
from compare import compare_with_llm,build_hospital_context
from format import response_format
from dotenv import load_dotenv
from langchain_community.vectorstores import FAISS
import os
import re
import json
from rapidfuzz import process, fuzz

load_dotenv()

INDEX_PATH = "faiss_index"

if not os.path.exists(INDEX_PATH):
    Build_index()

llm = None
embedding_model = None
vectorstore = None


import socket
def is_online() -> bool:
    """Check if internet is available."""
    try:
        socket.setdefaulttimeout(3)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect(("8.8.8.8", 53))  # Google DNS
        return True
    except OSError:
        return False
    
def initialize_models():
    global llm, embedding_model, vectorstore

    print("Models initializing...")

    if llm is None:
        llm = get_groq()

    if embedding_model is None:
        embedding_model = get_embeddings()

    if vectorstore is None:
        vectorstore = FAISS.load_local(
            INDEX_PATH,
            embedding_model,
            allow_dangerous_deserialization=True
        )
        print("Total documents in FAISS index:", vectorstore.index.ntotal)

    print("Initialization completed")


def preprocess_query(query):
    query = query.lower().strip()
    query = re.sub(r"^(who is|what is|tell me about)\s+", "", query)
    return query.strip()


def Chat_response(user_input: str,user_session: dict) -> str:

    user_input = preprocess_query(user_input)
    
    if is_greeting(user_input):
        return greeting_response()

    if not is_relevant_query(user_input):#if the query is not relevant to the healthcare ...
        return out_of_scope_response()
    # Extracting entities using LLM
    #entities = extract_entities(user_input,llm)
    
    #extracting entities without llm..
    entities=extract_entities_no_llm(user_input)

    district = entities.get("district")
    specialization = entities.get("specialization")
    

    # Fuzzy correction
    district = correct_with_fuzzy(district, DISTRICTS)
    specialization=normalize_specialization(specialization)#normalizing the spec before checking for fuzzy...
    specialization = correct_with_fuzzy(specialization, SPECIALIZATIONS)

    print("Detected district:", district)
    print("Detected specialization:", specialization)

    docs = vectorstore.similarity_search(user_input, k=50)
    print("Searched docs:",len(docs))

    docs = post_filter(docs, district, specialization)
    docs = docs[:10]
    print("Lata...",docs[0])
    
    print("Retrieved docs:", len(docs))
    
    

    if not docs:
        return "Sorry, I could not find any PM-JAY hospitals matching your request."

    context = "\n\n".join([doc.page_content for doc in docs])
     # Save to Flask session
    # Store only doc page_content + metadata, not full objects
    user_session["last_docs"] = [
        {"page_content": d.page_content, "metadata": d.metadata}
        for d in docs
    ]
    user_session["last_district"] = district
    user_session["last_specialization"] = specialization
    user_session["last_offset"] = 10
    user_session.modified = True  # tell Flask session was change
    
    ##compare the hospitals...
    if is_compare_query(user_input):
        if not is_online():
            return offline_message()

        global llm
        if llm is None:
            llm = get_groq()

        # 🔥 Get LLM explanation
        text = compare_with_llm(docs, user_input, llm)

        # 🔥 ADD UI (buttons + map)
        ui = response_format(docs, specialization)

        return text + ui

    return response_format(docs,specialization)#Direct response without using llm....


def handle_followup(user_session: dict) -> str:
    from langchain_core.documents import Document

    raw_docs = user_session.get("last_docs", [])
    offset = user_session.get("last_offset", 0)
    specialization = user_session.get("last_specialization")

    if not raw_docs:
        return "<p>Sorry, I don't have any previous results. Please ask a new question!</p>"

    # Rebuild Document objects from session data
    all_docs = [
        Document(page_content=d["page_content"], metadata=d["metadata"])
        for d in raw_docs
    ]

    next_docs = all_docs[offset: offset + 10]

    if not next_docs:
        return "<p>✅ You've seen all available hospitals. Try a new search!</p>"

    user_session["last_offset"] = offset + 10
    user_session.modified = True

    total = len(all_docs)
    remaining = total - user_session["last_offset"]

    response = f"<p>📋 <b>Showing results {offset + 1}–{offset + len(next_docs)} of {total}</b></p>"
    response += response_format(next_docs, specialization)

    if remaining > 0:
        response += f"<p>📋 <b>{remaining}</b> more available. Type <b>'show more'</b> to continue.</p>"
    else:
        response += "<p>✅ That's all the hospitals for your query!</p>"

    return response