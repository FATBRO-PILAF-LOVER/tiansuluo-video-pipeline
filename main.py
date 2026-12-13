# -*- coding: utf-8 -*-
"""天素罗 AI 视频流水线 — 总调度入口

用法（命令行跑通）：
    python main.py "天素罗在草地上被风吹得滚来滚去"

流程（对齐 Zealman H3 工作流的真实能力）：
    主题 -> 模块1 编剧(Zealman结构化剧本) -> 模块2 组装(剧本+参考图)
         -> 模块3 上传参考图+提交生成 -> 下载成片
         -> (可选) 模块4 FFmpeg 后处理

注意：Zealman 工作流是"一次调用生成一整段连续视频"（含多个 [Shot]），
因此默认单段模式；若后续需要多段拼接，再启用模块 4。
"""

import sys
import json

import config
import module1_编剧 as m1
import module2_提示词转换 as m2
import module3_生成 as m3
import module4_拼接 as m4


def run_pipeline(theme: str, workflow_path: str = None, ref_images: list = None):
    config.ensure_dirs()
    print(f"\n=== 开始生成，主题：{theme} ===\n")

    # 参考图列表
    if ref_images is None:
        ref_images = m2.list_ref_images()
    print(f"[准备] 参考图 {len(ref_images)} 张: {ref_images}")

    # 1. 编剧
    print("[1/4] 大模型编剧（Zealman 结构化剧本）...")
    script = m1.generate_script(theme, ref_image_count=len(ref_images))
    info = m1.parse_script_to_segments(script)
    script_path = m1.save_script(script)
    print(f"  剧本已生成：{info['subject_count']} 个角色绑定、{info['shot_count']} 个分镜、约 {info['duration_sec']}s -> {script_path}")

    # 2. 组装
    print("[2/4] 组装提示词 + 参考图...")
    batch = m2.build_batch(script, info["duration_sec"], ref_images)
    print(f"  已组装 {len(batch)} 个生成任务")

    # 3. 生成
    print("[3/4] 提交生成任务...")
    if workflow_path is None:
        workflow_path = f"{config.WORKFLOW_DIR}/captured_workflow_api.json"
    try:
        wf = m3.load_workflow_template(workflow_path)
    except FileNotFoundError:
        print("  ⚠ 未找到 workflow 模板，跳过生成步骤。")
        print(f"  请确认 {workflow_path} 存在（阶段 A 已从 history 抓取）。")
        return None

    client = m3.ComfyUIClient()

    # 先上传所有参考图到服务器
    uploaded = []
    for local_name in ref_images:
        local_path = f"{config.REFS_DIR}/{local_name}"
        try:
            server_name = m3.upload_image_to_server(client, local_path)
            uploaded.append(server_name)
            print(f"  已上传参考图: {local_name} -> {server_name}")
        except Exception as e:
            print(f"  ⚠ 上传失败 {local_name}: {e}")

    # 用服务器端文件名替换
    for item in batch:
        item["ref_images"] = uploaded if uploaded else item["ref_images"]

    results = m3.generate_batch(wf, batch, client)
    shot_paths = [r["path"] for r in results]

    # 4. 后处理（单段模式通常无需拼接，直接交付）
    print("[4/4] 交付成片...")
    if len(shot_paths) == 1:
        final_path = shot_paths[0]
        print(f"\n=== 完成！成片输出: {final_path} ===\n")
    else:
        final_path = m4.concat_shots(shot_paths)
        print(f"\n=== 完成！拼接成片: {final_path} ===\n")
    return final_path


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('用法: python main.py "创作主题" [workflow_json路径]')
        sys.exit(1)
    theme = sys.argv[1]
    wf_path = sys.argv[2] if len(sys.argv) > 2 else None
    run_pipeline(theme, wf_path)
