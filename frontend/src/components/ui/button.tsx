import * as React from "react";
import { cn } from "@/lib/utils";

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "default" | "outline" | "ghost" | "secondary" | "accent" | "danger";
  size?: "default" | "sm" | "lg" | "icon";
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "default", size = "default", ...props }, ref) => {
    return (
      <button
        ref={ref}
        className={cn(
          "inline-flex items-center justify-center gap-1.5 font-medium transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-300 focus-visible:ring-offset-1 disabled:pointer-events-none disabled:opacity-50",
          {
            "bg-slate-900 text-white hover:bg-slate-800 shadow-sm": variant === "default",
            "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50": variant === "outline",
            "text-slate-600 hover:bg-slate-100 hover:text-slate-900": variant === "ghost",
            "bg-slate-100 text-slate-800 hover:bg-slate-200": variant === "secondary",
            "bg-indigo-600 text-white hover:bg-indigo-500 shadow-sm": variant === "accent",
            "bg-rose-600 text-white hover:bg-rose-500 shadow-sm": variant === "danger",
            "h-9 px-4 text-sm rounded-lg": size === "default",
            "h-8 px-3 text-xs rounded-lg": size === "sm",
            "h-10 px-6 text-sm rounded-xl": size === "lg",
            "h-9 w-9 rounded-lg": size === "icon",
          },
          className
        )}
        {...props}
      />
    );
  }
);
Button.displayName = "Button";

export { Button };
