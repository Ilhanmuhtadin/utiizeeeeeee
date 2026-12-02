import hashlib
import re
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import streamlit as st
from pypdf import PdfReader, PdfWriter
import sys
import subprocess

try:
    from streamlit_sortables import sort_items
except ModuleNotFoundError:
    subprocess.check_call([
        sys.executable,
        "-m", "pip", "install", "streamlit-sortables"
    ])
    from streamlit_sortables import sort_items

def open_pdf(data):
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise ValueError("PDF dilindungi password. Buka proteksinya terlebih dahulu.")
    if not len(reader.pages):
        raise ValueError("PDF tidak memiliki halaman.")
    return reader


def parse_ranges(value, total):
    """Nomor halaman dimulai dari 1; rentang inklusif."""
    groups = []
    for part in value.split(","):
        match = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not match:
            raise ValueError("Format range salah. Contoh: 1-3, 5, 7-10.")
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if not 1 <= start <= end <= total:
            raise ValueError(f"Range {part.strip()} tidak valid. Halaman tersedia: 1-{total}.")
        groups.append((start, end))
    return groups


def pdf_bytes(reader, pages):
    writer = PdfWriter()
    try:
        writer.append(reader, pages=list(pages), import_outline=False)
        output = BytesIO()
        writer.write(output)
        return output.getvalue()
    finally:
        writer.close()


def split_pdf(reader, groups, separate, base):
    if not separate:
        pages = [i for start, end in groups for i in range(start - 1, end)]
        return pdf_bytes(reader, pages), f"{base}.pdf", "application/pdf"
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as zip_file:
        for n, (start, end) in enumerate(groups, 1):
            suffix = str(start) if start == end else f"{start}-{end}"
            zip_file.writestr(f"{base}_{n:03d}_hal_{suffix}.pdf", pdf_bytes(reader, range(start - 1, end)))
    return output.getvalue(), f"{base}.zip", "application/zip"


def merge_pdfs(readers):
    writer = PdfWriter()
    try:
        for reader in readers:
            writer.append(reader)
        output = BytesIO()
        writer.write(output)
        return output.getvalue()
    finally:
        writer.close()


def safe_name(value, fallback):
    value = re.sub(r"\.(pdf|zip)$", "", value.strip(), flags=re.I)
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", value).strip(". ")
    return value or fallback


def digest(data):
    return hashlib.sha256(data).hexdigest()


def show_download(key, signature):
    result = st.session_state.get(key)
    if result is not None and result[0] == signature:
        _, data, filename, mime, description = result
        st.success(description)
        st.download_button("Unduh hasil", data=data, file_name=filename, mime=mime,
                           key=f"download_{key}", use_container_width=True)


def split_tab():
    st.subheader("Split PDF")
    st.caption("Pisahkan atau ambil halaman tertentu dari satu file PDF.")
    uploaded = st.file_uploader("Upload satu PDF", type=["pdf"], accept_multiple_files=False, key="split_upload")
    if uploaded is None:
        return
    data = uploaded.getvalue()
    try:
        reader = open_pdf(data)
        total = len(reader.pages)
    except Exception as exc:
        st.error(f"PDF tidak dapat dibaca: {exc}")
        return
    st.metric("Total halaman", total)
    mode = st.radio("Metode split", ["Gabungkan halaman pilihan menjadi 1 PDF", "Pisahkan setiap range (ZIP)", "Pisahkan setiap halaman (ZIP)"], key="split_mode")
    if mode == "Pisahkan setiap halaman (ZIP)":
        groups = [(i, i) for i in range(1, total + 1)]
    else:
        value = st.text_input("Range halaman", value=f"1-{total}", key=f"range_{digest(data)}", placeholder="1-3, 5, 7-10")
        st.caption("Contoh: 1-3, 5, 7-10. Urutan dan pengulangan halaman mengikuti input.")
        try:
            groups = parse_ranges(value, total)
        except ValueError as exc:
            st.warning(str(exc))
            return
    separate = mode != "Gabungkan halaman pilihan menjadi 1 PDF"
    count = sum(end - start + 1 for start, end in groups)
    st.info(f"{count} halaman dipilih • {len(groups) if separate else 1} file PDF hasil")
    name = safe_name(st.text_input("Nama file hasil (tanpa ekstensi)", value=f"{Path(uploaded.name).stem}_split", key=f"split_name_{digest(data)}"), "hasil_split")
    signature = (digest(data), tuple(groups), separate, name)
    if st.button("Split PDF", type="primary", use_container_width=True, key="split_run"):
        st.session_state.pop("split_result", None)
        try:
            with st.spinner("Memproses PDF..."):
                result, filename, mime = split_pdf(reader, groups, separate, name)
            st.session_state["split_result"] = (signature, result, filename, mime, "PDF berhasil dipisahkan!")
        except Exception as exc:
            st.error(f"Gagal memproses PDF: {exc}")
    show_download("split_result", signature)


def merge_tab():
    st.subheader("Merge PDF")
    st.caption("Gabungkan beberapa file PDF menjadi satu dokumen.")
    uploads = st.file_uploader("Upload beberapa PDF", type=["pdf"], accept_multiple_files=True, key="merge_upload")
    if not uploads:
        return
    readers, rows, hashes = [], [], []
    for i, uploaded in enumerate(uploads, 1):
        data = uploaded.getvalue()
        try:
            reader = open_pdf(data)
        except Exception as exc:
            st.error(f"{uploaded.name}: {exc}")
            return
        readers.append(reader)
        hashes.append(digest(data))
        rows.append({"No.": i, "Nama file": uploaded.name, "Halaman": len(reader.pages)})
    st.metric("Total halaman", sum(len(reader.pages) for reader in readers))
    if len(readers) < 2:
        st.info("Upload minimal 2 PDF untuk menggabungkan file.")
        return
    st.markdown("**Atur urutan PDF**")
    st.caption("Klik, tahan, lalu geser file ke atas atau ke bawah. File paling atas menjadi halaman awal hasil penggabungan.")
    # Nomor ID membuat label tetap unik walaupun nama file sama.
    labels = [f"[{i + 1}]  📄  {u.name}  •  {len(readers[i].pages)} halaman"
              for i, u in enumerate(uploads)]
    label_to_index = {label: i for i, label in enumerate(labels)}
    batch = digest(repr(list(zip(hashes, [u.name for u in uploads]))).encode())
    sorted_labels = sort_items(labels, direction="vertical", key=f"merge_sort_{batch}",
                              custom_style="""
        .sortable-container { background: transparent; }
        .sortable-container-body { background: transparent; }
        .sortable-item, .sortable-item:hover {
            background: #f0f6ff; color: #183153;
            border: 1px solid #c8d9ef; border-radius: 8px;
            padding: 12px; margin: 6px 0; cursor: grab;
            text-align: left; white-space: normal; overflow-wrap: anywhere;
        }
        .sortable-item:active { cursor: grabbing; }
        .sortable-item::before { content: "\\2630  "; color: #56779c; }
    """)
    if sorted_labels is None:
        sorted_labels = labels
    if len(sorted_labels) != len(labels) or set(sorted_labels) != set(labels):
        st.warning("Daftar berubah. Silakan atur ulang urutan file.")
        return
    order = [label_to_index[label] for label in sorted_labels]
    st.markdown("**Urutan penggabungan final**")
    st.dataframe([{"Urutan": pos, "Nama file": uploads[i].name,
                   "Halaman": len(readers[i].pages)}
                  for pos, i in enumerate(order, 1)],
                 hide_index=True, use_container_width=True)
    name = safe_name(st.text_input("Nama file hasil (tanpa ekstensi)", value="hasil_gabungan", key="merge_name"), "hasil_gabungan")
    signature = (batch, tuple(order), name)
    if st.button("Merge PDF", type="primary", use_container_width=True, key="merge_run"):
        st.session_state.pop("merge_result", None)
        try:
            with st.spinner("Menggabungkan PDF..."):
                result = merge_pdfs([readers[i] for i in order])
            st.session_state["merge_result"] = (signature, result, f"{name}.pdf", "application/pdf", "PDF berhasil digabungkan!")
        except Exception as exc:
            st.error(f"Gagal menggabungkan PDF: {exc}")
    show_download("merge_result", signature)

def ai_tab():
    import streamlit as st
    import urllib.request
    import urllib.error
    import json
    import inspect

    st.title("🤖 Groq AI Chatbot")

    api_key = st.sidebar.text_input(
        "Groq API Key",
        type="password"
    )

    model = st.sidebar.selectbox(
        "Pilih Model",
        [
            "openai/gpt-oss-20b",
            "openai/gpt-oss-120b",
            "llama-3.3-70b-versatile"
        ]
    )

    temperature = st.sidebar.slider(
        "Temperature", 0.0, 1.0, 0.3
    )

    if "messages" not in st.session_state:
        st.session_state.messages = []

    if st.sidebar.button("Hapus Riwayat Chat"):
        st.session_state.messages = []
        st.rerun()

    if not api_key:
        st.info("Masukkan Groq API Key pada sidebar.")
        return


    def groq_chat(messages):

        url = "https://api.groq.com/openai/v1/chat/completions"

        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature
        }

        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key.strip()}",
                "Content-Type": "application/json",
                "User-Agent": "Streamlit-Groq-App/1.0",
                "Accept": "application/json"
            },
            method="POST"
        )

        with urllib.request.urlopen(request, timeout=120) as response:
            result = json.loads(response.read().decode("utf-8"))

        return result["choices"][0]["message"]["content"]

    # Area chat tetap; pesan baru ditambahkan setelah riwayat lama.
    options = {"height": 500, "border": True}
    if "autoscroll" in inspect.signature(st.container).parameters:
        options["autoscroll"] = True
    chat_history = st.container(**options)

    with chat_history:
        if not st.session_state.messages:
            st.caption("Mulai percakapan dengan Groq AI.")
        for message in st.session_state.messages:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])

    # Input tetap berada di bawah area chat, bukan di dalam area scroll.
    prompt = st.chat_input("Masukkan pertanyaan...", key="groq_chat_input")

    if prompt and prompt.strip():
        prompt = prompt.strip()
        user_message = {"role": "user", "content": prompt}
        st.session_state.messages.append(user_message)

        # Masukkan pesan dan respons ke dalam container yang sama.
        with chat_history:
            with st.chat_message("user"):
                st.markdown(prompt)
            with st.chat_message("assistant"):
                with st.spinner("Memproses jawaban..."):
                    try:
                        answer = groq_chat(st.session_state.messages)
                        if not answer:
                            raise ValueError("API tidak mengembalikan jawaban teks.")
                        st.markdown(answer)
                        st.session_state.messages.append({
                            "role": "assistant", "content": answer
                        })
                    except urllib.error.HTTPError as e:
                        st.error(f"API Error {e.code}: {e.read().decode('utf-8', errors='replace')}")
                    except Exception as e:
                        st.error(str(e))


def main():
    st.set_page_config(page_title="PDF Tools | Split & Merge", page_icon="📄", layout="centered")
    st.title("📄 PDF Tools")
    st.caption("Split dan merge PDF dalam satu aplikasi.")
    tab1, tab2, tab3 = st.tabs(["✂️ Split PDF", "📑 Merge PDF", "📑 AI"])
    with tab1:
        split_tab()
    with tab2:
        merge_tab()
    with tab3:
        ai_tab()

    
    st.divider()
    st.caption("File diproses di memori server Streamlit, tanpa layanan PDF eksternal.")


if __name__ == "__main__":
    main()
