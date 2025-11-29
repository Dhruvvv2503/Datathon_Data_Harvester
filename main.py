import os
import time
import asyncio
import json
import base64
import io
import requests
from typing import List

# FastAPI & Pydantic
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import uvicorn

# Image & PDF Processing
from pdf2image import convert_from_bytes
from PIL import Image

# AI Model (Google Gemini - Fastest for this)
import google.generativeai as genai

# --- CONFIGURATION ---
# TODO: PASTE YOUR API KEY INSIDE THE QUOTES BELOW
GOOGLE_API_KEY = "AIzaSyA6xBpZyYnmX8FpcVH5Shz9aYy3UWv-ZGM" 

genai.configure(api_key=GOOGLE_API_KEY)
model = genai.GenerativeModel('gemini-1.5-flash')

app = FastAPI()

# --- DATA MODELS ---
class BillRequest(BaseModel):
    document: str

# --- HELPER FUNCTIONS ---

def compress_image(image: Image.Image) -> str:
    """
    Resizes and compresses image to optimize speed and token usage.
    """
    # Resize if too massive (Limit to 1500px width/height)
    image.thumbnail((1500, 1500))
    
    img_byte_arr = io.BytesIO()
    # JPEG with quality 85 is the sweet spot for OCR
    image.save(img_byte_arr, format='JPEG', quality=85)
    return base64.b64encode(img_byte_arr.getvalue()).decode('utf-8')

async def analyze_page(base64_img: str, page_num: int):
    """
    Sends a single page to Gemini Flash asynchronously.
    """
    prompt = """
    You are an expert invoice data extractor.
    
    1. Identify 'page_type': "Bill Detail", "Final Bill", or "Pharmacy".
    2. Extract 'bill_items' rows accurately.
       - item_name: Exact text found.
       - item_rate: Unit price (float).
       - item_quantity: Qty (float).
       - item_amount: The row total (float).
    3. CRITICAL: 
       - Do NOT extract 'Subtotal', 'Tax', 'Discount', or 'Total Amount' lines as items. 
       - If a line says "Total", ignore it.
    
    Return JSON structure:
    {
        "page_type": "string",
        "bill_items": [
            {"item_name": "str", "item_rate": 0.0, "item_quantity": 0.0, "item_amount": 0.0}
        ]
    }
    """
    
    try:
        # Run the blocking AI call in a thread so it doesn't stop the server
        response = await asyncio.to_thread(
            model.generate_content,
            contents=[{'mime_type': 'image/jpeg', 'data': base64_img}, prompt],
            generation_config={"response_mime_type": "application/json"}
        )
        
        data = json.loads(response.text)
        data['page_no'] = str(page_num)
        
        # simple validation to ensure list exists
        if 'bill_items' not in data:
            data['bill_items'] = []
            
        return data, response.usage_metadata
    except Exception as e:
        print(f"Error on page {page_num}: {e}")
        return {"page_no": str(page_num), "bill_items": [], "page_type": "Error"}, None

# --- API ENDPOINT ---

@app.post("/extract-bill-data")
async def extract_bill_data(request: BillRequest):
    start_time = time.time()
    print(f"Processing: {request.document}")

    try:
        # 1. Download Document
        resp = requests.get(request.document)
        if resp.status_code != 200:
            return {"is_success": False, "error": "Failed to download document"}

        file_bytes = resp.content

        # 2. Convert to Images (Handles PDF or Image file)
        images = []
        if request.document.lower().endswith(".pdf"):
            # This uses the 'poppler' you installed via brew
            images = convert_from_bytes(file_bytes)
        else:
            # It's already an image
            images = [Image.open(io.BytesIO(file_bytes))]

        # 3. Process Pages in PARALLEL
        tasks = []
        for i, img in enumerate(images):
            b64_img = compress_image(img)
            tasks.append(analyze_page(b64_img, i + 1))
        
        # Wait for all pages to finish
        page_results = await asyncio.gather(*tasks)

        # 4. Aggregate Data
        pagewise_line_items = []
        total_tokens = 0
        total_items_count = 0
        
        for data, usage in page_results:
            pagewise_line_items.append(data)
            if usage:
                total_tokens += usage.total_token_count
            total_items_count += len(data.get('bill_items', []))

        process_time = time.time() - start_time
        print(f"Completed in {process_time:.2f} seconds")

        # 5. Final Response Structure
        return {
            "is_success": True,
            "token_usage": {
                "total_tokens": total_tokens,
                "input_tokens": 0, 
                "output_tokens": 0 
            },
            "data": {
                "pagewise_line_items": pagewise_line_items,
                "total_item_count": total_items_count
            }
        }

    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"is_success": False, "error": str(e)}

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)