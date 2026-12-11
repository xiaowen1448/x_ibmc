/**
 * 命令式确认 / 输入框。
 *
 * 旧版前端混用原生 confirm() 与自定义 confirmDialog()，且 promptDialog()
 * 用 null/'' 区分「取消」和「空输入」。这里保留同一语义：
 * - confirmDialog → true=确定，false=取消
 * - promptDialog  → string=确定，null=取消，''=确认但为空
 */
import { createVNode, ref } from 'vue';

import { IconifyIcon } from '@vben/icons';
import { Input, Modal } from 'ant-design-vue';

export interface ConfirmOptions {
  title?: string;
  content: string;
  okText?: string;
  cancelText?: string;
  /** 危险操作：按钮与图标标红 */
  danger?: boolean;
}

export interface PromptOptions {
  title?: string;
  label?: string;
  placeholder?: string;
  defaultValue?: string;
  okText?: string;
  /** 多行输入（RAID spec / BIOS 属性 JSON） */
  multiline?: boolean;
  rows?: number;
}

export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    Modal.confirm({
      title: options.title ?? '请确认',
      content: options.content,
      okText: options.okText ?? '确定',
      cancelText: options.cancelText ?? '取消',
      okButtonProps: { danger: options.danger ?? false },
      icon: options.danger
        ? createVNode(IconifyIcon, { icon: 'lucide:alert-triangle', class: 'text-red-500' })
        : undefined,
      onOk: () => resolve(true),
      onCancel: () => resolve(false),
    });
  });
}

export function promptDialog(
  options: PromptOptions,
): Promise<null | string> {
  return new Promise<null | string>((resolve) => {
    const value = ref(options.defaultValue ?? '');
    const renderInput = () =>
      createVNode(
        options.multiline ? Input.TextArea : Input,
        {
          value: value.value,
          rows: options.rows ?? 6,
          placeholder: options.placeholder ?? '请输入',
          onChange: (e: any) => {
            value.value = e?.target?.value ?? '';
          },
        },
        null,
      );

    Modal.confirm({
      title: options.title ?? '请输入',
      content: options.label
        ? createVNode('div', { class: 'flex flex-col gap-2' }, [
            createVNode('span', { class: 'text-xs text-gray-500' }, options.label),
            renderInput(),
          ])
        : renderInput(),
      okText: options.okText ?? '确定',
      cancelText: '取消',
      onOk: () => resolve(value.value),
      onCancel: () => resolve(null),
    });
  });
}

/** 破坏性操作的二次确认（旧版固件升级用的「再次确认」模式） */
export function dangerConfirm(
  content: string,
  title = '危险操作',
): Promise<boolean> {
  return confirmDialog({ title, content, danger: true, okText: '我确认，继续' });
}
