import { Circle, CircleCheck } from 'lucide-react';

export default function ReadToggle({ read, onToggle, label }) {
    const action = read ? '標示為未讀' : '標示為已讀';
    const Icon = read ? CircleCheck : Circle;
    return (
        <button type="button" className={`read-toggle${read ? ' is-on' : ''}`} title={action} aria-label={label ? undefined : action} onClick={onToggle}>
            <Icon size={20} aria-hidden="true" />{label && (read ? '已讀' : '標示為已讀')}
        </button>
    );
}
