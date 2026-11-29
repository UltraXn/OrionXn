"""
Script de Entrenamiento QLoRA para OrionXn (Clon Digital de Nero)
Optimizado para GPUs de 8GB - 12GB VRAM con Unsloth & SFTTrainer.
"""

import os
import sys
from pathlib import Path

import torch

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def train():
    print("🚀 Iniciando Pipeline de Fine-Tuning QLoRA para Orion...")

    # 1. Verificar GPU NVIDIA disponible
    if not torch.cuda.is_available():
        print("❌ No se detectó GPU con soporte CUDA. Se requiere una GPU NVIDIA (RTX 3060/4060 o similar).")
        return

    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024**3)
    print(f"🎮 GPU Detectada: {gpu_name} ({vram_gb:.2f} GB VRAM)")

    # Importar Unsloth
    try:
        from datasets import load_dataset
        from transformers import TrainingArguments
        from trl import SFTTrainer
        from unsloth import FastLanguageModel
    except ImportError:
        print("⚠️ Instalando dependencias de Unsloth y TRL...")
        os.system("pip install --no-deps unsloth 'xformers<0.0.28' 'trl<0.9.0' peft accelerate bitsandbytes")
        from datasets import load_dataset
        from transformers import TrainingArguments
        from trl import SFTTrainer
        from unsloth import FastLanguageModel

    # 2. Parámetros del Modelo
    max_seq_length = 2048
    model_name = "NousResearch/Hermes-3-Llama-3.1-8B"
    dataset_file = "data/orion_discord_train.jsonl"
    output_dir = "orion_lora_adapter"

    if not Path(dataset_file).exists():
        print(f"❌ No se encontró el dataset en {dataset_file}. Ejecuta primero scripts/prepare_discord_dataset.py.")
        return

    # 3. Cargar Modelo Base en 4-Bit (NF4)
    print(f"📦 Cargando modelo base cuantizado: {model_name}...")
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=model_name,
        max_seq_length=max_seq_length,
        dtype=None,  # Auto detección (Float16/Bfloat16)
        load_in_4bit=True,  # 4-bit QLoRA
    )

    # 4. Inyectar Adaptadores LoRA
    print("🔧 Configurando adaptadores LoRA (Rank 16, Alpha 32)...")
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=3407,
    )

    # 5. Formatear Dataset a ChatML
    print("📜 Formateando dataset para entrenamiento...")

    def format_prompts(examples):
        convos = examples["messages"]
        texts = [tokenizer.apply_chat_template(convo, tokenize=False, add_generation_prompt=False) for convo in convos]
        return {"text": texts}

    dataset = load_dataset("json", data_files={"train": dataset_file}, split="train")
    dataset = dataset.map(format_prompts, batched=True)
    print(f"   -> Total de conversaciones para entrenamiento: {len(dataset)}")

    # 6. Configurar Entrenamiento
    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=dataset,
        dataset_text_field="text",
        max_seq_length=max_seq_length,
        dataset_num_proc=2,
        packing=False,
        args=TrainingArguments(
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            warmup_steps=10,
            num_train_epochs=3,
            learning_rate=2e-4,
            fp16=not torch.cuda.is_bf16_supported(),
            bf16=torch.cuda.is_bf16_supported(),
            logging_steps=10,
            optim="adamw_8bit",
            weight_decay=0.01,
            lr_scheduler_type="cosine",
            seed=3407,
            output_dir="training_checkpoints",
        ),
    )

    # 7. Ejecutar Fine-Tuning
    print("\n⚡ ¡Iniciando entrenamiento QLoRA! Esto tomará ~15-25 minutos...")
    trainer.train()

    # 8. Guardar Adaptador LoRA
    print(f"\n💾 Guardando adaptador LoRA en ./{output_dir}...")
    model.save_pretrained(output_dir)
    tokenizer.save_pretrained(output_dir)

    # 9. Exportar a GGUF Cuantizado (Q4_K_M)
    print("🔄 Exportando modelo final a formato GGUF (Q4_K_M)...")
    try:
        model.save_pretrained_gguf("orion_q4_k_m", tokenizer, quantization_method="q4_k_m")
        print("✅ ¡Archivo orion_q4_k_m.gguf exportado con éxito!")
    except Exception as e:
        print(f"ℹ️ Exportación GGUF omitida: {e}")

    print("\n🎉 ¡ENTRENAMIENTO COMPLETADO EXITOSAMENTE!")
    print(f"El adaptador está listo en ./{output_dir} para subir a Hugging Face o correr en Ollama/Cloudflare.")


if __name__ == "__main__":
    train()
