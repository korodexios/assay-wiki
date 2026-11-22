---
title: GPU inference server
tags: [inference, llama, gpu]
---
# GPU inference server

A single desktop GPU with 12 GB of memory serves language and embedding models to the whole lab. The
server is llama.cpp in router mode, listening on port 8181 behind the proxy.

## One model at a time

The router is configured with a single instance. When a request names a model that is not loaded, the
router unloads the current one and loads the requested one. This takes between two and ten seconds
depending on the size. Two large models do not fit into 12 GB together, which is why requests for an
embedding model and a reranker must be made one after another and not at the same time.

## Idle behaviour

Every model has an idle timeout of 300 seconds. After that the weights are released from the GPU
memory even though the router still lists the model as loaded, and the next request wakes it up again.
A model can be unloaded explicitly by posting its name to the unload endpoint of the router, which is
useful before starting a game on the same machine.

## Settings that matter

The embedding model runs with a context of 16384 tokens and a quantised key and value cache to save
memory. Chat models use a much larger context. Flash attention is enabled for all models. All layers
are offloaded to the GPU, so the processor is almost idle during inference.

## Typical timings

A cold start of the embedding model takes about seven seconds. A batch of thirty two short texts is
embedded in under a second once the model is warm. Reranking twenty candidate passages takes about
a second and a half.

## Why not two GPUs

A second GPU was considered. It would allow the embedder and the reranker to stay loaded together,
but the extra power draw and the noise were judged not worth it for the current load.
